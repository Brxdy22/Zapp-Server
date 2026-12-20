"""dev149: cold-start race, counters, rotating log, deep health, try_another hint, decode-error transcode."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock


from zapp import health, live
from zapp.live import Remux
from test_failover import FakeDc, chunks, job


class Counters(unittest.TestCase):
    def test_percentiles_and_persist(self):
        with tempfile.TemporaryDirectory() as d:
            c = health.Counters()
            c.attach(d)
            for x in range(1, 101):
                c.start_time(x / 10)
            c.inc("stalls", 2)
            c.flush()
            c2 = health.Counters()
            c2.attach(d)
            sn = c2.snapshot()
            self.assertEqual(sn["stalls"], 2)
            self.assertEqual(sn["starts"], 100)
            self.assertLess(sn["start_p50"], sn["start_p95"])

    def test_empty_percentiles(self):
        sn = health.Counters().snapshot()
        self.assertIsNone(sn["start_p50"])

    def test_ring_cap(self):
        c = health.Counters()
        for _ in range(500):
            c.start_time(1)
        self.assertEqual(len(c.times), health.KEEP_TIMES)

    def test_file_log_rotates(self):
        import logging
        with tempfile.TemporaryDirectory() as d:
            before = list(logging.getLogger().handlers)
            p = health.setup_file_log(d)
            self.assertTrue(p and Path(p).parent.is_dir())
            for h in logging.getLogger().handlers:
                if h not in before:
                    self.assertEqual(h.backupCount, 5)
                    logging.getLogger().removeHandler(h)
                    h.close()

    def test_newest_segment_age(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(health.newest_segment_age(d))
            (Path(d) / "j").mkdir()
            (Path(d) / "j" / "1.ts").write_bytes(b"x")
            self.assertLess(health.newest_segment_age(d), 5)


class Race(unittest.TestCase):
    def pump(self, **over):
        dc = FakeDc()
        j = job(dc)
        j.started = time.time()
        j.proc = None
        j.fail = None
        j.connected = False
        j.reconnecting = False

        async def opn():
            return type("R", (), {"aiter_bytes": lambda self: chunks([None]), "aclose": lambda self: asyncio.sleep(0)})(), None
        j._open = opn
        with mock.patch.multiple(live, POLL=0.01, SILENCE_FIRST=0.3, RACE_AFTER=0.05, RECONNECTS=0, **over):
            asyncio.run(asyncio.wait_for(j._pump(), 5))
        return dc, j

    def test_cold_silence_asks_next_stream(self):
        dc, j = self.pump(RACE=True, NEXT_STREAM=True)
        self.assertEqual(dc.posts, ["/proxy/ts/next_stream/u1"])

    def test_race_off(self):
        dc, _ = self.pump(RACE=False, NEXT_STREAM=True)
        self.assertEqual(dc.posts, [])

    def test_defaults(self):
        self.assertEqual(live.SILENCE_FIRST, 8)
        self.assertLess(live.RACE_AFTER, live.SILENCE_FIRST)


class Decode(unittest.TestCase):
    def mk(self):
        lv = live.Live.__new__(live.Live)
        lv.trans, lv.decerr, lv.jobs = set(), {}, {}
        lv.lock = asyncio.Lock()
        return lv

    def test_off_by_default(self):
        lv = self.mk()
        with mock.patch.object(live, "TRANSCODE_AFTER", 0):
            r = asyncio.run(lv.decode_error("u"))
        self.assertFalse(r["transcode"])
        self.assertEqual(lv.trans, set())

    def test_flags_after_n(self):
        lv = self.mk()
        with mock.patch.object(live, "TRANSCODE_AFTER", 3):
            rs = [asyncio.run(lv.decode_error("u")) for _ in range(3)]
        self.assertEqual([r["transcode"] for r in rs], [False, False, True])
        self.assertIn("u", lv.trans)


class Hint(unittest.TestCase):
    def test_try_another(self):
        from zapp import main

        class S:
            async def _pick(self, k):
                return 1

            async def state(self, k):
                return {"pick": 1, "sources": [{"account": 1, "name": "a", "quality": "", "failed": True},
                                               {"account": 2, "name": "b", "quality": "hd", "failed": False}]}
        req = type("Q", (), {"app": type("A", (), {"state": type("T", (), {"sources": S()})()})()})()
        h = asyncio.run(main._alts(req, 5))
        self.assertEqual(h["code"], "try_another")
        self.assertEqual([x["account"] for x in h["sources"]], [2])
        r = main._down_json(502, h)
        self.assertEqual(json.loads(r.body)["hint"]["code"], "try_another")
        self.assertEqual(json.loads(r.body)["code"], "provider_down")

    def test_no_pick_no_hint(self):
        from zapp import main

        class S:
            async def _pick(self, k):
                return None
        req = type("Q", (), {"app": type("A", (), {"state": type("T", (), {"sources": S()})()})()})()
        self.assertIsNone(asyncio.run(main._alts(req, 5)))
        self.assertNotIn("hint", json.loads(main._down_json(502).body))


if __name__ == "__main__":
    unittest.main()
