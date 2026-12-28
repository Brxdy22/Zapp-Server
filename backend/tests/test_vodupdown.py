"""VOD upstream 5xx hold (0.6-dev72): a source that answers 5xx is held 2, 5, 15, 30 s; inside the hold nothing
opens upstream (no ffmpeg restart, no probe), the client gets a fast 502 with Retry-After. A 2xx clears it,
a busy answer (BUSY) is no hold. No network."""
import asyncio
import json
import time
import unittest

from zapp import main as zmain, vod as zvod
from zapp.vod import UpstreamDown, down_wait

from test_vodmulti import setup

_N = zvod.OPEN_RETRIES


def setUpModule():  # the hold ladder itself; the retry before it: test_openretry133
    zvod.OPEN_RETRIES = 0


def tearDownModule():
    zvod.OPEN_RETRIES = _N


class R:
    def __init__(self, status):
        self.status_code = status
        self.headers = {}

    async def aclose(self):
        pass

    async def aiter_raw(self, n):
        yield b"x"


def run(f, status=500):
    async def go():
        v, s, tmp, conn = setup()
        opens = []

        async def open_stream(path, hdr):
            opens.append(path)
            return R(v._status)

        v._status = status
        v.dc.open_stream = open_stream
        try:
            await f(v, opens)
        finally:
            await v.close()
            conn.close()
            tmp.cleanup()
    asyncio.run(go())


class UpDown(unittest.TestCase):
    def test_ladder(self):
        self.assertEqual([down_wait(n) for n in (1, 2, 3, 4, 5, 9)], [2, 5, 15, 30, 30, 30])

    def test_5xx_holds_then_ladder_then_clears(self):
        async def f(v, opens):
            st, _, body = await v.proxy(5, None, True)
            self.assertEqual((st, body, len(opens)), (502, None, 1))
            self.assertEqual(v.held(5).fails, 1)
            self.assertLessEqual(v.held(5).wait, 2)
            # inside the hold: no upstream open at all (viewer or the local ffmpeg link)
            for viewer in (True, False):
                st, _, _ = await v.proxy(5, None, viewer)
                self.assertEqual(st, 502)
            self.assertEqual(len(opens), 1)
            # hold over: one open, fails again -> 5 s
            for e in v.down.values():
                e[1] = time.time() - 0.01
            await v.proxy(5, None, True)
            self.assertEqual(len(opens), 2)
            h = v.held(5)
            self.assertEqual((h.fails, h.status), (2, 500))
            self.assertGreater(h.wait, 4)
            # other titles are never held by it
            self.assertIsNone(v.held(6))
            # works again: the hold goes
            for e in v.down.values():
                e[1] = time.time() - 0.01
            v._status = 200
            st, _, body = await v.proxy(5, None, True)
            self.assertEqual(st, 200)
            async for _ in body:
                pass
            self.assertEqual(v.down, {})
        run(f)

    def test_busy_is_no_hold(self):
        async def f(v, opens):
            st, _, _ = await v.proxy(5, None, True)
            self.assertEqual(st, 502)
            self.assertIsNone(v.held(5))
            self.assertEqual(v.down, {})
        run(f, status=503)

    def test_no_ffmpeg_or_probe_inside_hold(self):
        async def f(v, opens):
            await v.proxy(5, None, True)
            with self.assertRaises(UpstreamDown):
                await v.hls_start(5, "remux", {"duration": 60}, 3)
            self.assertEqual(v.jobs, {})
            with self.assertRaises(UpstreamDown):
                await v.info(5)
            self.assertEqual(len(opens), 1)
        run(f)

    def test_old_hold_starts_over(self):
        v = zvod.Vod.__new__(zvod.Vod)
        v.down, v.stuck = {}, {}
        v.meta = {5: ({}, {"account": 1})}
        v.note_down(5, 1, 500, now=1000)
        v.note_down(5, 1, 500, now=1003)
        self.assertEqual(v.down[(5, 1)][0], 2)
        v.note_down(5, 1, 502, now=1003 + 5 + zvod.DOWN_KEEP + 1)
        self.assertEqual(v.down[(5, 1)][:1], [1])
        self.assertIsNotNone(v.held(5, now=1003 + 5 + zvod.DOWN_KEEP + 2))

    def test_answer(self):
        r = zmain._held(UpstreamDown(500, 4.2, 2))
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.headers["retry-after"], "5")
        d = json.loads(r.body)
        self.assertEqual((d["reason"], d["status"], d["retry"], d["tries"]), ("upstream", 500, 5, 2))


if __name__ == "__main__":
    unittest.main()
