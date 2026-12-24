"""Slow-source failover (0.6-dev131): a VOD session whose source stalls again and again, streams well under the
file's bitrate, or answers BUSY (429) mid-play moves (Auto only) to the next source with a free slot; the slow one
is played last for that title SLOW_TTL; the viewer's next play / segment request gets one 409 (moved) so the player
re-sources at the same spot. A hand-picked source is never overridden. No network."""
import asyncio
import unittest

from zapp import sources as zsrc, vod as zvod
from zapp.vod import SourceMoved

from test_vodmulti import setup
from test_vodstall78 import R, drain

_SW = zvod.SLOW_SWITCH


def setUpModule():  # 1.3.2.5: the mid-play slow move is off by default (VOD_SLOW_SWITCH=1); these test the old path
    zvod.SLOW_SWITCH = True


def tearDownModule():
    zvod.SLOW_SWITCH = _SW


class Slow(R):
    """Fake upstream: each part after a small delay (a slow feed)."""

    def __init__(self, parts, delay=0.01, status=206):
        super().__init__(parts, status=status)
        self.delay = delay

    async def aiter_raw(self, n):
        for p in self.parts:
            await asyncio.sleep(self.delay)
            yield p


def run(f, answers, limits=(2, 2), stall=0.05, win=None):
    async def go():
        v, s, tmp, conn = setup(limits)
        opens = []
        q = list(answers)

        async def open_stream(path, hdr):
            opens.append((path, hdr.get("Range")))
            return q.pop(0) if q else R(hang=True)

        v.dc.open_stream = open_stream
        old = zvod.STALL, zvod.SLOW_WIN, zvod.STALL_OK
        zvod.STALL = stall
        if win is not None:
            zvod.SLOW_WIN, zvod.STALL_OK = win, 0
        try:
            await s.accounts()  # limits
            await f(v, s, opens)
        finally:
            zvod.STALL, zvod.SLOW_WIN, zvod.STALL_OK = old
            await v.close()
            conn.close()
            tmp.cleanup()
    asyncio.run(go())


async def settle():
    for _ in range(20):
        await asyncio.sleep(0.01)


def acct(v, mid=5):
    return v.meta[mid][1].get("account")


class Stalls(unittest.TestCase):
    def test_two_stalls_move_auto_title(self):
        async def f(v, s, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(acct(v), 1)
            await drain(body)
            await settle()
            self.assertEqual(acct(v), 2)  # the next source
            self.assertIn(1, s.slowed[5])  # penalty for this title
            self.assertNotIn(5, s.failed)  # not a failure mark
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(st, 409)  # once: the player re-sources
            self.assertFalse(v.was_moved(5, "web"))
        run(f, [R([b"a"], hang=True), R(hang=True), R(hang=True), R(hang=True)])

    def test_one_stall_no_move(self):
        async def f(v, s, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(await drain(body), b"ab")
            await settle()
            self.assertEqual(acct(v), 1)
            self.assertFalse(s.slowed.get(5))
        run(f, [R([b"a"], hang=True), R([b"b"])])

    def test_hand_pick_never_overridden(self):
        async def f(v, s, opens):
            s.pick[5] = 1
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await drain(body)
            await settle()
            self.assertEqual(acct(v), 1)
            self.assertFalse(s.slowed.get(5))
            self.assertFalse(v.moved)
        run(f, [])

    def test_next_source_full_no_move_no_penalty(self):
        async def f(v, s, opens):
            other = await v.source(6, "tv")  # movie 6 holds account 1's ... and account 2's only slot below
            v.meta[6] = (v.meta[6][0], {**v.meta[6][1], "account": 2})
            other.account = 2
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await drain(body)
            await settle()
            self.assertEqual(acct(v), 1)
            self.assertFalse(s.slowed.get(5))
        run(f, [], limits=(2, 1))

    def test_one_source_only_no_move(self):
        async def f(v, s, opens):
            v.dc.data["/api/vod/movies/5/providers/"] = v.dc.data["/api/vod/movies/5/providers/"][:1]
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await drain(body)
            await settle()
            self.assertEqual(acct(v), 1)
            self.assertFalse(v.moved)
        run(f, [])


class Busy(unittest.TestCase):
    def test_reopen_429_moves(self):
        async def f(v, s, opens):
            await v.source(5)
            st, h, body = await v.proxy(5, "bytes=0-", False)  # ffmpeg's link
            self.assertEqual(await drain(body), b"x")
            await settle()
            self.assertEqual(acct(v), 2)
            self.assertTrue(v.moved)
        run(f, [R([b"x"], hang=True), R(status=429)])

    def test_first_open_429_before_any_byte_left_to_probe_fallback(self):
        async def f(v, s, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(st, 502)
            await settle()
            self.assertEqual(acct(v), 1)  # the probe's own fallback handles a first refusal
        run(f, [R(status=429)])


class Rate(unittest.TestCase):
    def test_slow_feed_under_bitrate_moves(self):
        async def f(v, s, opens):
            v.rates[5] = 10 << 20  # 10 MB/s file, the feed brings ~100 KB/s
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await drain(body)
            await settle()
            self.assertEqual(acct(v), 2)
        run(f, [Slow([b"x" * 1000] * 30)], win=0.1)

    def test_fast_feed_stays(self):
        async def f(v, s, opens):
            v.rates[5] = 1000  # 1 KB/s file
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await drain(body)
            await settle()
            self.assertEqual(acct(v), 1)
        run(f, [Slow([b"x" * 1000] * 30)], win=0.1)

    def test_paused_reader_never_counts(self):
        async def f(v, s, opens):
            v.rates[5] = 200_000  # the feed is instant, our reader is the slow one
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            async for _ in body:
                await asyncio.sleep(0.01)
            await settle()
            self.assertEqual(acct(v), 1)
        run(f, [R([b"x" * 1000] * 30)], win=0.1)

    def test_rate_from_probe_note(self):
        async def f(v, s, opens):
            v._note({"id": 5, "bitrate": 8_000_000})
            self.assertEqual(v.rates[5], 1_000_000)
            v._note({"id": 6, "bitrate": None})
            self.assertNotIn(6, v.rates)
        run(f, [])


class Penalty(unittest.TestCase):
    def test_slow_source_played_last_then_pick_clears(self):
        async def f(v, s, opens):
            await v.source(5, "web")
            s.slowed[5] = {1: zsrc.time.time()}
            new = await s.choose(5, None, v.meta[5][1])
            self.assertEqual(new["account"], 2)
            await s.set_pick(5, None)
            self.assertNotIn(5, s.slowed)
        run(f, [])

    def test_penalty_expires(self):
        async def f(v, s, opens):
            s.slowed[5] = {1: zsrc.time.time() - zsrc.SLOW_TTL - 1}
            self.assertEqual(s._slow(5), set())
        run(f, [])

    def test_all_others_failed_slow_one_still_plays(self):
        async def f(v, s, opens):
            await v.source(5, "web")
            s.slowed[5] = {1: zsrc.time.time()}
            s.failed[5] = {2: zsrc.time.time()}
            new = await s.choose(5, None, v.meta[5][1])
            self.assertEqual(new["account"], 1)
        run(f, [])


class SlowMemory(unittest.TestCase):
    """1.3.2.5: switch off: a slow source is only remembered; the next start plays it last (hand pick first)."""

    def test_mark_then_next_start_avoids(self):
        async def f(v, s, opens):
            await v.source(5, "web")
            self.assertIs(v.slow_mark.__func__, zsrc.Sources.mark_slow)
            v.slow_mark(5, 1)
            self.assertEqual(v.meta[5][1]["account"], 1)  # what plays is untouched
            new = await s.choose(5, None, v.meta[5][1])
            self.assertEqual(new["account"], 2)
        run(f, [])

    def test_hand_pick_beats_slow_mark(self):
        async def f(v, s, opens):
            await v.source(5, "web")
            s.pick[await s._pkey(5)] = 1
            s.mark_slow(5, 1)
            new = await s.choose(5, None, v.meta[5][1])
            self.assertEqual(new["account"], 1)
        run(f, [])

    def test_slow_hit_off_marks_only(self):
        marks = []
        v = zvod.Vod.__new__(zvod.Vod)

        async def slowed(*a):
            raise AssertionError("no move")

        v.slowed, v.slow_mark = slowed, lambda k, a: marks.append((k, a))

        class S:
            slow = closed = False
            account = 1

        zvod.SLOW_SWITCH = False
        try:
            v._slow_hit(5, S(), "test")
        finally:
            zvod.SLOW_SWITCH = True
        self.assertEqual(marks, [(5, 1)])

    def test_mark_expires(self):
        async def f(v, s, opens):
            s.mark_slow(5, 1)
            s.slowed[5][1] -= zsrc.SLOW_TTL + 1
            self.assertEqual(s._slow(5), set())
        run(f, [])


class Moved(unittest.TestCase):
    def test_segment_says_moved_once(self):
        async def f(v, s, opens):
            v.moved[(5, "web")] = zvod.time.time()
            with self.assertRaises(SourceMoved):
                await v.segment(5, "remux", 0, v="web")
            self.assertFalse(v.was_moved(5, "web"))
        run(f, [])

    def test_old_mark_ignored(self):
        async def f(v, s, opens):
            v.moved[(5, "")] = zvod.time.time() - zvod.MOVED_KEEP - 1
            self.assertFalse(v.was_moved(5))
        run(f, [])

    def test_mark_moved_owner_and_viewer(self):
        async def f(v, s, opens):
            await v.source(5, "web")
            await v.source(5, "tv")
            v.mark_moved(5, 1)
            self.assertEqual(set(v.moved), {(5, "web"), (5, "tv")})
        run(f, [])


if __name__ == "__main__":
    unittest.main()


class NoSwitchDefault(unittest.TestCase):
    """1.3.2.5: default (VOD_SLOW_SWITCH unset): a slow source is logged, never moved mid-play."""

    def test_default_off(self):
        self.assertFalse(_SW)

    def test_slow_hit_stays(self):
        called = []

        async def slowed(*a):
            called.append(a)

        class S:
            slow = False
            closed = False
            account = 1

        v = zvod.Vod.__new__(zvod.Vod)
        v.slowed, v.slow_mark = slowed, None
        src = S()
        zvod.SLOW_SWITCH = False
        try:
            asyncio.run(self._hit(v, src))
        finally:
            zvod.SLOW_SWITCH = True
        self.assertEqual(called, [])
        self.assertTrue(src.slow)

    async def _hit(self, v, src):
        v._slow_hit(5, src, "test")
        await asyncio.sleep(0)
