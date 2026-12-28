"""VOD source switch hardening: provider slot gap after a close, warm start at the resume spot (one upstream
open per start), the account Dispatcharr really plays, and "source busy" for a hand-picked source (no silent
fallback). No network."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from zapp import db, main, vod as zvod
from zapp.settings import Settings
from zapp.sources import Sources
from zapp.vod import GAP, SourceBusy, actual_of, gap_wait

from test_sources import FakeDc, FakeShows, rel


class Pure(unittest.TestCase):
    def test_gap(self):
        now = 100.0
        self.assertEqual(gap_wait({}, 1, now), 0)
        self.assertAlmostEqual(gap_wait({1: 99.5}, 1, now), GAP - 0.5)
        self.assertEqual(gap_wait({1: 90.0}, 1, now), 0)  # long ago
        self.assertEqual(gap_wait({2: 99.5}, 1, now), 0)  # another provider
        self.assertAlmostEqual(gap_wait({2: 99.5}, 1, now, lambda a, b: True), GAP - 0.5)  # same server
        self.assertEqual(gap_wait({1: 99.5}, None, now), 0)

    def test_warm_seg(self):
        self.assertEqual(main.warm_seg(None), 0)
        self.assertEqual(main.warm_seg("x"), 0)
        self.assertEqual(main.warm_seg("nan"), 0)
        self.assertEqual(main.warm_seg("5"), 0)
        self.assertEqual(main.warm_seg("117"), 18)  # player asks 19: inside the job
        self.assertEqual(main.warm_seg("-4"), 0)

    def test_actual_of(self):
        st = {"vod_connections": [{"connections": [
            {"client_id": "vod_1", "m3u_profile": {"account_id": 3}},
            {"client_id": "vod_2", "m3u_profile": {}}]}]}
        self.assertEqual(actual_of(st, "vod_1"), 3)
        self.assertIsNone(actual_of(st, "vod_2"))
        self.assertIsNone(actual_of(st, "vod_9"))
        self.assertIsNone(actual_of(None, "vod_1"))
        self.assertIsNone(actual_of(st, None))


def setup(order=None):
    tmp = tempfile.TemporaryDirectory()
    conn = db.connect(Path(tmp.name))
    st = Settings(conn)
    if order:
        st.put({"providerOrder": order})
    dc = FakeDc({"/api/vod/movies/5/": {"id": 5, "uuid": "u5", "name": "A Movie"},
                 "/api/vod/movies/5/providers/": [rel(1), rel(2)],
                 "/api/m3u/accounts/": [{"id": 1, "name": "A", "server_url": "http://one.invalid:80/x"},
                                        {"id": 2, "name": "B", "server_url": "http://ONE.invalid/y"},
                                        {"id": 3, "name": "C", "server_url": "http://two.invalid"}]})
    v = zvod.Vod(dc, conn, Path(tmp.name) / "vod", 0)
    s = Sources(dc, st, FakeShows({}), v)
    return v, s, tmp, conn


class Hooks(unittest.TestCase):
    def test_same_provider_from_accounts(self):
        async def go():
            v, s, tmp, conn = setup()
            try:
                await s.set_pick(5, 1)  # reads accounts once (hosts)
                self.assertTrue(s.same_provider(1, 2))
                self.assertFalse(s.same_provider(1, 3))
                self.assertFalse(s.same_provider(1, 9))
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_new_session_waits_after_close(self):
        async def go():
            v, s, tmp, conn = setup()
            slept = []
            real = asyncio.sleep

            async def sl(t):
                slept.append(t)
                await real(0)
            try:
                await s.set_pick(5, 2)
                v.closed_at[1] = time.time()  # account 1 (same server as 2) just closed
                with mock.patch.object(zvod.asyncio, "sleep", sl):
                    await v.source(5)
                self.assertTrue(slept and 1.5 < slept[0] <= GAP)
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_stop_records_close(self):
        async def go():
            v, s, tmp, conn = setup()
            try:
                src = await v.source(5)
                src.opens = 1
                await v.release(5)  # a plain stop (next episode, another title): no wait added
                self.assertEqual(v.closed_at, {})
                src = await v.source(5)
                src.opens = 1
                await v.forget(5)  # a source switch
                self.assertIn(src.account, v.closed_at)
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_picked_busy_falls_back_then_busy(self):
        async def go():
            v, s, tmp, conn = setup()
            tried = []

            async def probe(mid):
                _, r = await v._meta(mid)
                tried.append(r["account"])
                src = await v.source(mid)
                src.status = 458
                raise RuntimeError("probe failed")

            v._probe = probe
            try:
                await s.set_pick(5, 2)
                with self.assertRaises(SourceBusy) as cm:
                    await v.info(5)
                self.assertEqual(cm.exception.account, 1)
                self.assertEqual(tried, [2, 1])  # the other source is tried, then "busy"
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_auto_busy_falls_back(self):
        async def go():
            v, s, tmp, conn = setup()
            tried = []

            async def probe(mid):
                _, r = await v._meta(mid)
                tried.append(r["account"])
                if r["account"] == 1:
                    (await v.source(mid)).status = 458
                    raise RuntimeError("probe failed")
                return {"id": mid, "acct": r["account"], "auto": "direct"}

            v._probe = probe
            try:
                info = await v.info(5)
                self.assertEqual((tried, info["acct"]), ([1, 2], 2))
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_state_actual(self):
        async def go():
            v, s, tmp, conn = setup()
            try:
                await v._meta(5)
                src = await v.source(5)
                self.assertIsNone((await s.state(5))["actual"])
                src.actual = 1  # Zapp asked 1 (auto): same
                self.assertIsNone((await s.state(5))["actual"])
                src.actual = 2
                self.assertEqual((await s.state(5))["actual"], 2)
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
