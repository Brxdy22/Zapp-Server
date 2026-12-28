"""0.6-dev132: no silent loop back to a failed VOD source. The slow switch / a full account never moves a title
to a source that failed for it; everything failed before = a fresh start at the top of the order (first play
and the player's retry round still work); a hand-picked source that fails is never left silently (the player
shows the error). No network."""
import asyncio
import unittest

from zapp import sources as zsrc

from test_sources import AUTO, make, rel
from test_vodslow131 import acct, run, settle
from test_vodstall78 import R, drain


class SlowSwitch(unittest.TestCase):
    def test_slow_switch_never_moves_to_failed(self):
        async def f(v, s, opens):
            s.order = lambda: [2, 1]  # 2 first in the order: the old code moved back to it
            await v.source(5, "web")
            v.meta[5] = (v.meta[5][0], {**v.meta[5][1], "account": 1})
            s.failed[5] = {2: zsrc.time.time()}
            self.assertFalse(await s.slow(5, 1, "test"))
            self.assertEqual(acct(v), 1)  # stays on the slow one (it plays), no move to the failed one
            self.assertFalse(v.moved)
            self.assertFalse(s.slowed.get(5))  # nowhere to go: no penalty
        run(f, [])

    def test_stalls_all_others_failed_no_move(self):
        async def f(v, s, opens):
            s.order = lambda: [2, 1]
            s.failed[5] = {2: zsrc.time.time()}
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(acct(v), 1)
            await drain(body)
            await settle()
            self.assertEqual(acct(v), 1)
            self.assertFalse(v.moved)
        run(f, [R([b"a"], hang=True)] + [R(hang=True) for _ in range(3)])

    def test_reroute_skips_failed(self):
        async def f(v, s, opens):
            s.order = lambda: [2, 1]
            await v._meta(5)
            s.failed[5] = {2: zsrc.time.time()}
            self.assertIsNone(await s.reroute(5, {1}))
        run(f, [])


class FreshStart(unittest.TestCase):
    def test_all_failed_first_play_top_of_order(self):
        s, v, st, tmp, conn = make({"/api/vod/movies/5/providers/": [rel(1), rel(2), rel(3, "mkv")]}, order=[3])
        s.failed[5] = {1: zsrc.time.time(), 2: zsrc.time.time(), 3: zsrc.time.time()}
        out = asyncio.run(s.choose(5, None, AUTO))
        self.assertEqual(out["account"], 3)  # something plays (a fresh try), the order's first
        out = asyncio.run(s.choose(5, None, AUTO, avoid={3}))
        self.assertEqual(out["account"], 1)  # never a full one
        conn.close(), tmp.cleanup()

    def test_retry_round_after_all_failed(self):
        s, v, st, tmp, conn = make({"/api/vod/movies/5/providers/": [rel(1), rel(2)]})
        v.meta[5] = ({}, {"account": 1})
        asyncio.run(s.fallback(5, 1))
        v.meta[5] = ({}, {"account": 2})
        self.assertFalse(asyncio.run(s.fallback(5, 2)))  # nothing left: the player says so / loops later
        asyncio.run(s.again(5))
        self.assertEqual(s._failed(5), set())
        self.assertEqual(asyncio.run(s.choose(5, None, AUTO))["account"], 1)
        conn.close(), tmp.cleanup()


class HandPick(unittest.TestCase):
    def test_picked_fallback_keeps_pick(self):
        s, v, st, tmp, conn = make({"/api/vod/movies/5/providers/": [rel(1), rel(2)]})
        asyncio.run(s.set_pick(5, 2))
        v.meta[5] = ({}, {"account": 2})
        self.assertTrue(asyncio.run(s.fallback(5, 2)))
        self.assertEqual(s.pick.get(5), 2)
        self.assertEqual(s._failed(5), {2})
        self.assertEqual(asyncio.run(s.choose(5, None, AUTO))["account"], 1)
        conn.close(), tmp.cleanup()

    def test_picked_probe_failure_falls_back(self):
        async def f(v, s, opens):
            await s.set_pick(5, 2)
            tried = []

            async def probe(mid, *a):
                _, r = await v._meta(mid)
                tried.append(r["account"])
                raise RuntimeError("probe failed")

            v._probe = probe
            with self.assertRaises(RuntimeError):
                await v.info(5)
            self.assertEqual(tried, [2, 1])
            self.assertEqual(s.pick.get(5), 2)
            v.meta[5] = ({}, {"account": 1})
            self.assertEqual(await s.fell_back(5), "Provider 2")
            v.meta[5] = ({}, {"account": 2})
            self.assertIsNone(await s.fell_back(5))
        run(f, [])

    def test_auto_probe_failure_still_falls_back(self):
        async def f(v, s, opens):
            tried = []

            async def probe(mid, *a):
                _, r = await v._meta(mid)
                tried.append(r["account"])
                if r["account"] == 1:
                    raise RuntimeError("probe failed")
                return {"id": mid, "acct": r["account"], "auto": "direct", "tracks": {}}

            v._probe = probe
            res = await v.info(5)
            self.assertEqual(res["acct"], 2)
            self.assertEqual(tried, [1, 2])
        run(f, [])

    def test_all_failed_probe_raises(self):
        async def f(v, s, opens):
            async def probe(mid, *a):
                raise RuntimeError("probe failed")

            v._probe = probe
            with self.assertRaises(RuntimeError):
                await v.info(5)
            self.assertEqual(s._failed(5), {1, 2})
        run(f, [])


if __name__ == "__main__":
    unittest.main()
