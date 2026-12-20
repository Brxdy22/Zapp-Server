"""0.6-dev143: faster live zap on the server. A stale cached channel list after a restart is served at once and
refreshed in the background (first live start after a deploy waited ~1.5 s for the channel fetch); a channel
missing from the cached copy waits for that refresh. No network."""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zapp import TV_APP, db, devices, live
from zapp.channels import KEY, TTL, Channels
from zapp.live import Live

OLD = [{"id": 1, "uuid": "u1", "name": "A"}]
NEW = OLD + [{"id": 2, "uuid": "u2", "name": "B"}]


class Dc:
    def __init__(self, chans):
        self.chans = chans
        self.gate = None  # asyncio.Event: the channel fetch waits for it
        self.calls = 0

    async def get_json(self, path, **kw):
        if "channels/channels" in path:
            self.calls += 1
            if self.gate is not None:
                await self.gate.wait()
            return self.chans
        return []


class StaleBoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def cache(self, chans, age):
        self.conn.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                          (KEY, json.dumps({"channels": chans, "groups": [], "ord": 3}), time.time() - age))
        self.conn.commit()

    def test_stale_copy_served_without_waiting(self):
        self.cache(OLD, TTL + 600)
        dc = Dc(NEW)

        async def run():
            dc.gate = asyncio.Event()  # the fetch hangs until released
            ch = Channels(dc, self.conn)
            data = await asyncio.wait_for(ch.get(), 0.5)  # no wait for the hung fetch
            self.assertEqual([c["id"] for c in data["channels"]], [1])
            self.assertEqual((await ch.find(1))["uuid"], "u1")
            self.assertIsNotNone(ch.task)
            dc.gate.set()
            await ch.task
            self.assertIn(2, ch.by_id)  # background refresh landed
            self.assertEqual(dc.calls, 1)
            await ch.get()
            self.assertEqual(dc.calls, 1)  # fresh now: no second fetch

        asyncio.run(run())

    def test_missing_channel_waits_for_refresh(self):
        self.cache(OLD, TTL + 600)
        dc = Dc(NEW)

        async def run():
            dc.gate = asyncio.Event()
            ch = Channels(dc, self.conn)
            asyncio.get_running_loop().call_later(0.05, dc.gate.set)
            c = await asyncio.wait_for(ch.find(2), 2)
            self.assertEqual(c["uuid"], "u2")  # new channel found after the refresh, not a 404

        asyncio.run(run())

    def test_unknown_channel_still_none(self):
        self.cache(OLD, TTL + 600)

        async def run():
            ch = Channels(Dc(OLD), self.conn)
            self.assertIsNone(await ch.find(99))

        asyncio.run(run())

    def test_no_cache_still_fetches_first(self):
        dc = Dc(NEW)

        async def run():
            ch = Channels(dc, self.conn)
            data = await ch.get()
            self.assertEqual(len(data["channels"]), 2)
            self.assertEqual(dc.calls, 1)

        asyncio.run(run())

    def test_fresh_cache_no_fetch(self):
        self.cache(OLD, 10)
        dc = Dc(NEW)

        async def run():
            ch = Channels(dc, self.conn)
            await ch.get()
            self.assertIsNone(ch.task)
            self.assertEqual(dc.calls, 0)

        asyncio.run(run())

    def test_failed_background_refresh_keeps_stale(self):
        self.cache(OLD, TTL + 600)

        class Down:
            async def get_json(self, path, **kw):
                raise OSError("down")

        async def run():
            ch = Channels(Down(), self.conn)
            await ch.get()
            await ch.task
            self.assertEqual((await ch.find(1))["uuid"], "u1")
            self.assertIsNone(await ch.find(2))

        asyncio.run(run())


PL = "#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:2.0,\n1.ts\n"


class BurstIdle143(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.job = SimpleNamespace(dir=self.dir, caught_up=False, started=time.time(), name="Ch")
        self.lv = Live.__new__(Live)

    def tearDown(self):
        self.tmp.cleanup()

    def seg(self, name, age):
        p = self.dir / name
        p.write_bytes(b"x")
        t = time.time() - age
        os.utime(p, (t, t))

    def test_default_and_env(self):
        if "LIVE_BURST_IDLE_MS" not in os.environ:
            self.assertEqual(live.BURST_IDLE, 0.25)
        for raw, want in (("400", 400), ("50", 100), ("9999", 2000), ("x", 250), ("", 250)):
            with mock.patch.dict(os.environ, {"LIVE_BURST_IDLE_MS": raw}):
                self.assertEqual(live._env_int("LIVE_BURST_IDLE_MS", 250, 100, 2000), want, raw)
        self.assertIn('BURST_IDLE = _env_int("LIVE_BURST_IDLE_MS", 250, 100, 2000) / 1000',
                      Path(live.__file__).read_text())

    def test_burst_gap_still_waits(self):
        self.seg("1.ts", 0.2)
        self.seg("2.ts", 0.1)  # in-burst gaps measured <= 0.1 s
        with mock.patch.object(live, "BURST_IDLE", 0.25):
            self.assertFalse(self.lv._caught_up(self.job, PL))

    def test_paced_after_quarter_second(self):
        self.seg("1.ts", 0.5)
        self.seg("2.ts", 0.3)  # dev142 (0.4) still waited here
        with mock.patch.object(live, "BURST_IDLE", 0.25):
            self.assertTrue(self.lv._caught_up(self.job, PL))


class TvApp(unittest.TestCase):
    def test_tv_app_096(self):
        self.assertFalse(devices.older(TV_APP))  # pinned since 1.0-rc1 in test_rc1
        self.assertTrue(devices.older("0.9.5"))
        self.assertTrue(devices.older("0.9.6"))


if __name__ == "__main__":
    unittest.main()
