"""VOD stall guards (0.6-dev78): Dispatcharr can wedge the newest response of a quick range hop (ffmpeg reading an
mkv header then jumping to the seek point): headers come, bytes never do, the job waits forever on its first
segment. 1) the byte proxy reopens a silent upstream response at the byte it stopped on (STALL s, at most
STALL_REOPENS in a row); 2) a new HLS job with no first segment in FIRST_WAIT s is restarted once. No network."""
import asyncio
import os
import time
import unittest

from zapp import vod as zvod
from zapp.vod import range_of

from test_vodmulti import setup


class R:
    """Fake upstream response: sends parts, then hangs (hang=True) or ends."""

    def __init__(self, parts=(), hang=False, status=206):
        self.status_code = status
        self.headers = {"content-length": "100"}
        self.parts, self.hang, self.closed = list(parts), hang, False

    async def aclose(self):
        self.closed = True

    async def aiter_raw(self, n):
        for p in self.parts:
            yield p
        if self.hang:
            await asyncio.sleep(3600)


def run(f, answers, stall=0.05):
    async def go():
        v, s, tmp, conn = setup()
        opens = []
        q = list(answers)

        async def open_stream(path, hdr):
            opens.append(hdr.get("Range"))
            return q.pop(0) if q else R(hang=True)

        v.dc.open_stream = open_stream
        old = zvod.STALL
        zvod.STALL = stall
        try:
            await f(v, opens)
        finally:
            zvod.STALL = old
            await v.close()
            conn.close()
            tmp.cleanup()
    asyncio.run(go())


async def drain(body, cap=5.0):
    out = b""

    async def go():
        nonlocal out
        async for c in body:
            out += c
    await asyncio.wait_for(go(), cap)
    return out


class Range(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(range_of(None), (0, ""))
        self.assertEqual(range_of(""), (0, ""))
        self.assertEqual(range_of("bytes=100-"), (100, ""))
        self.assertEqual(range_of("bytes=100-199"), (100, "199"))
        self.assertEqual(range_of("bytes=-500"), (None, ""))
        self.assertEqual(range_of("bytes=1-2,5-6"), (None, ""))
        self.assertEqual(range_of("junk"), (None, ""))


class Stall(unittest.TestCase):
    def test_silent_response_reopened_at_same_byte(self):
        async def f(v, opens):
            st, h, body = await v.proxy(5, "bytes=100-", True, "web")
            self.assertEqual(st, 206)
            self.assertEqual(await drain(body), b"abcdef")
            self.assertEqual(opens, ["bytes=100-", "bytes=100-"])
        run(f, [R(hang=True), R([b"abc", b"def"])])

    def test_reopen_after_some_bytes_keeps_offset_and_end(self):
        async def f(v, opens):
            st, h, body = await v.proxy(5, "bytes=100-199", True, "web")
            self.assertEqual(await drain(body), b"abcdef")
            self.assertEqual(opens, ["bytes=100-199", "bytes=103-199"])
        run(f, [R([b"abc"], hang=True), R([b"def"])])

    def test_no_range_reopens_from_bytes_sent(self):
        async def f(v, opens):
            st, h, body = await v.proxy(5, None, True, "web")
            self.assertEqual(await drain(body), b"abcd")
            self.assertEqual(opens, [None, "bytes=2-"])
        run(f, [R([b"ab"], hang=True), R([b"cd"])])

    def test_gives_up_after_reopens(self):
        async def f(v, opens):
            v.slowed = None  # dev131: no slow-source switch here (the old give-up path)
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(await drain(body), b"")
            self.assertEqual(len(opens), 1 + zvod.STALL_REOPENS)
        run(f, [])

    def test_reopen_5xx_ends_and_holds(self):
        d, zvod.OPEN_RETRY_S = zvod.OPEN_RETRY_S, 0
        self.addCleanup(setattr, zvod, "OPEN_RETRY_S", d)
        async def f(v, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(await drain(body), b"x")
            self.assertIsNotNone(v.held(5))
        run(f, [R([b"x"], hang=True), R(status=500), R(status=500), R(status=500)])

    def test_newer_request_wins_no_reopen(self):
        async def f(v, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            it = body.__aiter__()
            self.assertEqual(await anext(it), b"a")
            st2, h2, body2 = await v.proxy(5, "bytes=50-", True, "web")  # ffmpeg seeks: the old one is dropped
            rest = b""
            try:
                async for c in it:
                    rest += c
            except Exception:
                pass
            self.assertEqual(await drain(body2), b"z")
            self.assertEqual(opens, ["bytes=0-", "bytes=50-"])  # the dropped response was never reopened
        run(f, [R([b"a"], hang=True), R([b"z"])])

    def test_slow_reader_is_not_a_stall(self):
        async def f(v, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            it = body.__aiter__()
            self.assertEqual(await anext(it), b"a")
            await asyncio.sleep(0.2)  # ffmpeg paused / browser not pulling: 4x STALL, no upstream wait
            self.assertEqual(await anext(it), b"b")
            self.assertEqual(opens, ["bytes=0-"])
            await body.aclose()
        run(f, [R([b"a", b"b"])])

    def test_flowing_data_never_reopens(self):
        async def f(v, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(await drain(body), b"x" * 50)
            self.assertEqual(opens, ["bytes=0-"])
        run(f, [R([b"x"] * 50)])


class FakeProc:
    def __init__(self):
        self.returncode = None

    def send_signal(self, sig):
        pass

    def terminate(self):
        self.returncode = -15

    async def wait(self):
        return self.returncode


def run_jobs(f, produce, trickle=False):
    """produce(n) -> True when the n-th started job writes its first segment. trickle: upstream bytes keep coming
    (slowly) for every job."""
    async def go():
        v, s, tmp, conn = setup()
        started = []

        async def fake_run(job):
            job.dir.mkdir(parents=True)
            job.proc = FakeProc()
            n = len(started)
            started.append(job)
            if trickle:
                async def drip():
                    while job.proc.returncode is None:
                        job.src.rx += 100
                        job.src.rx_at = time.time()
                        await asyncio.sleep(0.05)
                asyncio.create_task(drip())
            if produce(n):
                async def later():
                    await asyncio.sleep(0.05)
                    (job.dir / f"{job.start}.ts").write_bytes(b"ts")
                asyncio.create_task(later())

        async def info(mid, refresh=False, v=""):
            return {"auto": "remux", "duration": 3000, "tracks": {}}

        old_run, old_wait, old_silent, old_seg = zvod.HlsJob.run, zvod.FIRST_WAIT, zvod.FIRST_SILENT, zvod.SEG_WAIT
        zvod.HlsJob.run = fake_run
        zvod.FIRST_WAIT, zvod.FIRST_SILENT, zvod.SEG_WAIT = 0.3, 0.2, 1.5
        v.info = info
        try:
            await f(v, started)
        finally:
            zvod.HlsJob.run, zvod.FIRST_WAIT, zvod.FIRST_SILENT, zvod.SEG_WAIT = old_run, old_wait, old_silent, old_seg
            for j in list(v.jobs.values()):
                j.stopping = True
            v.jobs.clear()
            await v.close()
            conn.close()
            tmp.cleanup()
    asyncio.run(go())


class FirstSegment(unittest.TestCase):
    def test_wedged_start_restarted_once_then_plays(self):
        async def f(v, started):
            t0 = time.time()
            p = await v.segment(5, "remux", 38, 0, "tv")
            self.assertIsNotNone(p)
            self.assertEqual(p.name, "38.ts")
            self.assertEqual(len(started), 2)
            self.assertTrue(started[1].retried)
            self.assertIs(started[0].next, started[1])
            self.assertTrue(started[0].stopping)
            self.assertLess(time.time() - t0, 1.2)
        run_jobs(f, lambda n: n == 1)

    def test_no_second_restart(self):
        async def f(v, started):
            p = await v.segment(5, "remux", 38, 0, "tv")
            self.assertIsNone(p)  # still nothing after the one restart: 404, the player retries / says so
            self.assertEqual(len(started), 2)
        run_jobs(f, lambda n: False)

    def test_normal_start_no_restart(self):
        async def f(v, started):
            p = await v.segment(5, "remux", 0, 0, "tv")
            self.assertIsNotNone(p)
            self.assertEqual(len(started), 1)
        run_jobs(f, lambda n: True)

    def test_slow_upstream_keeps_its_progress(self):
        async def f(v, started):
            p = await v.segment(5, "remux", 38, 0, "tv")
            self.assertIsNone(p)  # bytes trickle in: no restart (it would throw away what came), plain wait
            self.assertEqual(len(started), 1)
            self.assertFalse(started[0].stopping)
            started[0].proc.returncode = 0
        run_jobs(f, lambda n: False, trickle=True)

    def test_two_waiters_follow_the_restart(self):
        async def f(v, started):
            a, b = await asyncio.gather(v.segment(5, "remux", 38, 0, "tv"), v.segment(5, "remux", 38, 0, "tv"))
            self.assertIsNotNone(a)
            self.assertIsNotNone(b)
            self.assertEqual(len(started), 2)
        run_jobs(f, lambda n: n == 1)


if __name__ == "__main__":
    unittest.main()
