"""Stuck provider slot (upstream 460 / 458, or Dispatcharr's 500 while m3u-failover says stuck): the account is
left alone 60 s, no title failure, another source takes over, else SlotStuck. No network."""
import asyncio
import json
import time
import unittest

from zapp import main as zmain
from zapp.vod import STUCK_S, SlotStuck

from test_vodmulti import setup
from test_vodupdown import R


def run(f, status=460, limits=(2, 2)):
    async def go():
        v, s, tmp, conn = setup(limits)
        opens = []

        async def open_stream(path, hdr):
            opens.append(path)
            return R(status)

        v.dc.open_stream = open_stream
        try:
            await s.accounts()
            await v._meta(5)
            await f(v, s, opens)
        finally:
            await v.close()
            conn.close()
            tmp.cleanup()
    asyncio.run(go())


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


class Stuck(unittest.TestCase):
    def test_moves_without_marking_the_title(self):
        async def f(v, s, opens):
            a = v.meta[5][1]["account"]
            self.assertEqual((await v.proxy(5, None, True))[0], 502)
            await settle()
            self.assertEqual(len(opens), 1)  # no quick retry
            self.assertTrue(v.is_stuck(a))
            self.assertGreater(v.stuck[a], time.time() + STUCK_S - 5)
            self.assertNotEqual(v.meta[5][1]["account"], a)
            self.assertEqual((v.down, v.pause5, v.refused, s._failed(5)), ({}, {}, {}, set()))
            self.assertIsNone(v.held(5))
        run(f)

    def test_no_other_source_says_stuck(self):
        async def f(v, s, opens):
            for a in (1, 2):
                v.note_stuck(5, a)
            self.assertFalse(await v.unstick(5))
            self.assertIsInstance(v.held(5), SlotStuck)
            self.assertEqual((await v.proxy(5, None, True))[0], 502)
            self.assertEqual(opens, [])  # nothing opens upstream inside the back-off
            self.assertFalse(await s.fallback(5))
            self.assertEqual(s._failed(5), set())
            with self.assertRaises(SlotStuck):
                await v.info(5)
            body = json.loads(zmain._held(v.held(5)).body)
            self.assertTrue(body["stuck"])
            self.assertIn("retry in a minute", body["message"])
        run(f)

    def test_500_is_stuck_only_when_failover_says_so(self):
        async def f(v, s, opens):
            s.take([{"id": 1, "server_url": "http://127.0.0.1:8091"}, {"id": 2, "server_url": "http://x.invalid:80"}])
            self.assertEqual(s.ports, {1: 8091})
            v.slot_port = lambda a: None
            self.assertFalse(await v._slot_stuck(1, 500))
            self.assertTrue(await v._slot_stuck(1, 458))
            self.assertFalse(await v._slot_stuck(1, 503))
        run(f)


if __name__ == "__main__":
    unittest.main()
