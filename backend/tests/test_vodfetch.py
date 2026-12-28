"""VOD disk cache, read-ahead under Vod.proxy, against a fake upstream that serves one file by Range: full read,
second read from disk, tail hop, far seek, resume after a cut, another file on resume, two viewers, leaving,
no length, no room. No network."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from zapp import vod as zvod, vodcache, vodfetch

from test_vodmulti import setup

SIZE = 1000
DATA = bytes(i * 7 % 251 for i in range(SIZE))


class Resp:
    def __init__(self, up, start, end, status=206):
        self.up, self.start, self.end, self.status_code, self.closed = up, start, end, status, False
        self.data = up.data
        self.headers = {"content-length": str(end - start)}
        if status == 206:
            self.headers["content-range"] = f"bytes {start}-{end - 1}/{len(up.data)}"
        if not up.length:
            self.headers = {}

    async def aclose(self):
        self.closed = True

    async def aiter_raw(self, n):
        p = self.start
        stop = min(self.end, self.up.cuts.pop(0)) if self.up.cuts else self.end
        while p < stop:
            await asyncio.sleep(self.up.delay)
            if self.closed:
                raise RuntimeError("closed")
            q = min(p + 50, stop)
            yield self.data[p:q]
            p = q


class Up:
    def __init__(self, data=DATA):
        self.data, self.opens, self.cuts, self.delay, self.length, self.fail = data, [], [], 0.001, True, []

    async def open_stream(self, path, hdr):
        rng = hdr.get("Range")
        self.opens.append(rng)
        if self.fail and (st := self.fail.pop(0)):
            return Resp(self, 0, 0, st)
        a, b = zvod.range_of(rng)
        return Resp(self, a, int(b) + 1 if b else len(self.data), 206 if rng else 200)


def run(f, data=DATA, cap=1 << 30):
    async def go():
        v, s, tmp, conn = setup()
        up = Up(data)
        v.dc.open_stream = up.open_stream
        store = vodcache.Store(Path(tmp.name) / "cache", cap, 0)
        v.vcache = vodfetch.VodCache(store)
        old = vodfetch.AHEAD, vodfetch.OVERLAP, vodfetch.READ, zvod.STALL_OK, zvod.DOWN_STEPS
        vodfetch.AHEAD, vodfetch.OVERLAP, vodfetch.READ, zvod.STALL_OK, zvod.DOWN_STEPS = 200, 40, 100, 100, (0.01,)
        try:
            await s.accounts()
            await f(v, up, store)
        finally:
            vodfetch.AHEAD, vodfetch.OVERLAP, vodfetch.READ, zvod.STALL_OK, zvod.DOWN_STEPS = old
            await v.close()
            conn.close()
            tmp.cleanup()
    asyncio.run(go())


async def read(body, limit=None):
    out = b""
    async for c in body:
        out += c
        if limit and len(out) >= limit:
            break
    if limit:
        await body.aclose()
    return out


async def get(v, rng=None, viewer="web", limit=None):
    st, h, body = await v.proxy(5, rng, True, viewer)
    return st, h, await read(body, limit) if body else b""


async def until(cond):
    for _ in range(500):
        if cond():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("timeout")


def entry(store):
    return next(iter(store.entries.values()))


class ReadAhead(unittest.TestCase):
    def test_full_read_then_from_disk(self):
        async def f(v, up, store):
            st, h, out = await get(v)
            self.assertEqual((st, h["Content-Length"], out), (200, "1000", DATA))
            await until(lambda: entry(store).fetcher is None)
            st, h, out = await get(v, "bytes=100-199")
            self.assertEqual((st, h["Content-Range"], out), (206, "bytes 100-199/1000", DATA[100:200]))
            self.assertEqual(len(up.opens), 1)
            src = v.session(5, "web")
            self.assertTrue(src.rider)
            self.assertEqual(v.used(src.account), 0)  # disk only: no provider slot
            self.assertEqual((await get(v, "bytes=2000-"))[0], 416)
            self.assertEqual((await get(v, "bytes=-10"))[2], DATA[-10:])
        run(f)

    def test_read_ahead_goes_on_while_the_player_pauses(self):
        async def f(v, up, store):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await anext(body)
            await until(lambda: entry(store).complete)
            self.assertEqual(len(up.opens), 1)
            await body.aclose()
        run(f)

    def test_tail_hop_and_back(self):
        async def f(v, up, store):
            up.delay = 0.02
            await get(v, "bytes=0-", limit=50)
            st, h, out = await get(v, "bytes=900-")
            self.assertEqual((st, out), (206, DATA[900:]))
            self.assertEqual(up.opens[:2], ["bytes=0-", "bytes=900-"])
            st, h, out = await get(v, "bytes=0-")
            self.assertEqual(out, DATA)
            await until(lambda: entry(store).complete)
        run(f)

    def test_far_seek_then_holes_filled(self):
        async def f(v, up, store):
            up.delay = 0.02
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await anext(body)
            await body.aclose()
            st, h, out = await get(v, "bytes=600-", limit=100)
            self.assertEqual(out[:100], DATA[600:700])
            await until(lambda: entry(store).complete)
            self.assertEqual(entry(store).read(0, SIZE), DATA)
        run(f)

    def test_cut_upstream_resumes_with_overlap(self):
        async def f(v, up, store):
            up.cuts = [300]
            st, h, out = await get(v)
            self.assertEqual(out, DATA)
            self.assertEqual(up.opens, [None, "bytes=260-"])
        run(f)

    def test_other_file_on_resume_drops_the_record(self):
        async def f(v, up, store):
            up.cuts, up.delay = [300], 0.01
            st, h, body = await v.proxy(5, None, True, "web")
            first = await anext(body)
            e = entry(store)
            up.data = bytes(SIZE)  # same size, other bytes
            await until(lambda: e.dead)
            self.assertIsNone(store.get(*e.key))
            self.assertLess(len(first + await read(body)), SIZE)
        run(f)

    def test_refused_reopen_is_retried(self):
        async def f(v, up, store):
            up.cuts = [300]
            up.fail = [0, 404]
            st, h, body = await v.proxy(5, None, True, "web")
            await anext(body)
            await until(lambda: entry(store).complete)
            await body.aclose()
        run(f)

    def test_bounded_first_request_is_not_a_stall(self):
        async def f(v, up, store):
            stalls = []
            v.slowed = lambda *a: None
            v._stall_slow = lambda *a: stalls.append(1)
            st, h, out = await get(v, "bytes=0-1")
            self.assertEqual((st, out), (206, DATA[:2]))
            await until(lambda: entry(store).complete)
            self.assertEqual(stalls, [])
        run(f)

    def test_second_viewer_needs_no_slot(self):
        async def f(v, up, store):
            up.delay = 0.02
            st, h, a = await v.proxy(5, None, True, "web")
            await anext(a)
            v.limit = lambda acct: 1
            await v.room(5, "tv")
            self.assertEqual((await get(v, viewer="tv"))[2], DATA)
            await a.aclose()
        run(f)

    def test_two_viewers_one_connection(self):
        async def f(v, up, store):
            up.delay = 0.01
            a, b = await asyncio.gather(get(v, viewer="web"), get(v, viewer="tv"))
            self.assertEqual((a[2], b[2]), (DATA, DATA))
            self.assertEqual(len(up.opens), 1)
        run(f)

    def test_owner_leaves_other_viewer_takes_over(self):
        async def f(v, up, store):
            up.delay = 0.02
            st, h, a = await v.proxy(5, None, True, "web")
            await anext(a)
            st, h, b = await v.proxy(5, None, True, "tv")
            await anext(b)
            await v.release(5, "web")
            await until(lambda: entry(store).complete)
            self.assertGreaterEqual(len(up.opens), 2)
            await a.aclose()
            await b.aclose()
        run(f)

    def test_leaving_stops_the_read_ahead_and_keeps_the_part(self):
        async def f(v, up, store):
            up.delay = 0.02
            await get(v, limit=100)
            e = entry(store)
            await v.release(5, "web")
            await until(lambda: e.fetcher is None)
            have = e.present()
            self.assertTrue(0 < have < SIZE)
            await asyncio.sleep(0.1)
            self.assertEqual((e.present(), len(up.opens), e.refs), (have, 1, 0))
            st, h, out = await get(v)  # back: the part from disk, the rest fetched
            self.assertEqual(out, DATA)
            self.assertEqual(up.opens[1], f"bytes={have - 40}-")
        run(f)

    def test_no_length_passes_through(self):
        async def f(v, up, store):
            up.length = False
            st, h, out = await get(v)
            self.assertEqual((out, store.entries), (DATA, {}))
        run(f)

    def test_no_room_passes_through(self):
        async def f(v, up, store):
            st, h, out = await get(v)
            self.assertEqual((out, store.entries), (DATA, {}))
        run(f, cap=10)

    def test_first_open_refused_as_before(self):
        async def f(v, up, store):
            up.fail = [404]
            st, h, body = await v.proxy(5, None, True, "web")
            self.assertEqual((st, body, store.entries), (404, None, {}))
        run(f)

    def test_complete_file_wins_the_source_choice(self):
        async def f(v, up, store):
            e = store.open(2, "s2", SIZE, "mp4", 5)
            e.write(0, DATA)
            st, h, out = await get(v)
            self.assertEqual((v.meta[5][1]["account"], out, up.opens), (2, DATA, []))
            v.note_down(5, 2, 500)
            self.assertIsNone(v.held(5))
        run(f)

    def _slow(self, buf, bps):
        hits = []

        async def f(v, up, store):
            up.delay = 0.02
            v.slowed = lambda *a: None
            v._slow_hit = lambda mid, src, why: hits.append(why)
            v.rates[5] = bps
            old = zvod.SLOW_WIN, vodfetch.BUF_OK
            zvod.SLOW_WIN, vodfetch.BUF_OK = 0.05, buf
            try:
                st, h, body = await v.proxy(5, None, True, "web")
                await anext(body)
                await until(lambda: entry(store).present() > 700)
                await body.aclose()
            finally:
                zvod.SLOW_WIN, vodfetch.BUF_OK = old
        run(f)
        return hits

    def test_slow_source_with_a_full_buffer_is_kept(self):
        self.assertEqual(self._slow(buf=0, bps=10**6), [])

    def test_slow_source_with_a_low_buffer_is_reported(self):
        self.assertTrue(self._slow(buf=60, bps=10**6))


if __name__ == "__main__":
    unittest.main()
