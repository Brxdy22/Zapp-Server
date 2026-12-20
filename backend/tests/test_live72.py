"""0.6-dev72 live fixes: discontinuity per ffmpeg run after a reconnect (monotonic media sequence), only-client
channel kept on a reconnect, cold-start cool-down for starts that never fetch a segment, live slot guard."""
import asyncio
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from zapp import live
from zapp.live import Live, Remux, _compose


def seg(n, pdt="2026-01-01T00:00:00.000+0000"):
    return f"#EXTINF:2.000000,\n#EXT-X-PROGRAM-DATE-TIME:{pdt}\n{n}.ts\n"


def plist(first, n, disc=True):
    head = f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:{first}\n"
    return head + ("#EXT-X-DISCONTINUITY\n" if disc else "") + "".join(seg(first + k) for k in range(n))


def segs_of(text):
    return [int(ln[:-3]) for ln in text.splitlines() if ln.endswith(".ts")]


def tag(text, name):
    for ln in text.splitlines():
        if ln.startswith(name + ":"):
            return int(ln.split(":", 1)[1])
    return 0


class Compose(unittest.TestCase):
    def test_single_run_like_before(self):
        out = _compose(plist(100, 5), 59, [100])
        self.assertEqual(segs_of(out), [100, 101, 102, 103, 104])
        self.assertEqual(tag(out, "#EXT-X-MEDIA-SEQUENCE"), 100)
        self.assertEqual(out.count("#EXT-X-DISCONTINUITY\n"), 1)  # job start (discont_start)
        self.assertEqual(tag(out, "#EXT-X-DISCONTINUITY-SEQUENCE"), 0)

    def test_first_segment_deleted_counts(self):
        out = _compose(plist(103, 3, disc=False), 59, [100])
        self.assertEqual(tag(out, "#EXT-X-MEDIA-SEQUENCE"), 103)
        self.assertEqual(tag(out, "#EXT-X-DISCONTINUITY-SEQUENCE"), 1)
        self.assertNotIn("#EXT-X-DISCONTINUITY\n", out)

    def test_two_runs_monotonic_with_discontinuity(self):
        from zapp.live import _parse
        _, past = _parse(plist(100, 4))
        out = _compose(plist(104, 3), 59, [100, 104], past)
        self.assertEqual(segs_of(out), list(range(100, 107)))
        lines = out.splitlines()
        i = lines.index("104.ts")
        self.assertIn("#EXT-X-DISCONTINUITY", lines[i - 3:i])
        self.assertEqual(out.count("#EXT-X-DISCONTINUITY\n"), 2)
        # window moves past the first run: sequence + discontinuity sequence only count up
        seqs, discs = [], []
        for keep in (7, 5, 3, 2):
            o = _compose(plist(104, 3), keep, [100, 104], past)
            seqs.append(tag(o, "#EXT-X-MEDIA-SEQUENCE"))
            discs.append(tag(o, "#EXT-X-DISCONTINUITY-SEQUENCE"))
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(discs, [0, 1, 1, 2])

    def test_between_runs_serves_past(self):
        from zapp.live import _parse
        head, past = _parse(plist(100, 4))
        out = _compose("", 59, [100, 104], past, head)
        self.assertEqual(segs_of(out), [100, 101, 102, 103])
        self.assertEqual(tag(out, "#EXT-X-MEDIA-SEQUENCE"), 100)


class Dc:
    def __init__(self, clients):
        self.clients = clients
        self.posts = []

    async def get_json(self, path, **kw):
        return {"clients": self.clients}

    async def post(self, path, **kw):
        self.posts.append((path, kw.get("json")))
        return type("R", (), {"status_code": 200})()


def bare(dc, ua="ua-me"):
    j = Remux.__new__(Remux)
    j.dc, j.uuid, j.name, j.ua = dc, "u1", "t", ua
    return j


class Kick(unittest.TestCase):
    def test_only_client_kept_on_reconnect(self):
        dc = Dc([{"user_agent": "ua-me", "client_id": "a"}])
        asyncio.run(bare(dc)._kick(keep_alone=True))
        self.assertEqual(dc.posts, [])

    def test_with_others_ours_is_stopped(self):
        dc = Dc([{"user_agent": "ua-me", "client_id": "a"}, {"user_agent": "other", "client_id": "b"}])
        asyncio.run(bare(dc)._kick(keep_alone=True))
        self.assertEqual(dc.posts, [("/proxy/ts/stop_client/u1", {"client_id": "a"})])

    def test_real_stop_still_kicks(self):
        dc = Dc([{"user_agent": "ua-me", "client_id": "a"}])
        asyncio.run(bare(dc)._kick())
        self.assertEqual(len(dc.posts), 1)


class FakeJob:
    """Stand-in for Remux in the Live table (no ffmpeg, no upstream)."""
    made = []

    def __init__(self, dc, uuid, root, name="", audio=None, lang=""):
        self.uuid, self.name = uuid, name or uuid
        self.dir = Path(root) / uuid
        self.plist = self.dir / "index.m3u8"
        self.discs, self.past, self.head, self.min_seq = [100], [], [], None
        self.viewers, self.anon, self.released = {}, 0.0, None
        self.served, self.seen, self.last, self.started = 0, set(), time.time(), time.time()
        self.caught_up, self.tracks, self.fail, self.audio = True, None, None, None
        self.stopped = False
        FakeJob.made.append(self)

    async def start(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.plist.write_text(plist(100, 3))
        (self.dir / "100.ts").write_bytes(b"x")

    alive = property(lambda self: not self.stopped)
    touch_viewer = Remux.touch_viewer
    release = Remux.release
    should_stop = Remux.should_stop

    async def stop(self):
        self.stopped = True


class Table(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        FakeJob.made = []
        self.p = mock.patch.object(live, "Remux", FakeJob)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        shutil.rmtree(self.tmp, True)

    def run_in(self, coro_fn):
        async def go():
            lv = Live(None, Path(self.tmp) / "live")
            try:
                return await coro_fn(lv)
            finally:
                lv.reaper.cancel()
        return asyncio.run(go())

    def test_cooldown_after_two_idle_starts(self):
        async def go(lv):
            for _ in range(2):
                body, why = await lv.playlist("c1", "v0", start="s1")
                self.assertIsNotNone(body)
                lv._drop(lv.jobs["c1"], idle=True)  # went idle: no segment ever asked
            body, why = await lv.playlist("c1", "v0", start="s1")
            self.assertIsNone(body)
            self.assertEqual(why["reason"], "cooldown")
            self.assertGreaterEqual(why["retry"], live.COLD_BASE - 1)
            self.assertEqual(len(FakeJob.made), 2)  # no third upstream start
            body, _ = await lv.playlist("c1", "v0", start="s2")  # a new user start is never held
            self.assertIsNotNone(body)
        self.run_in(go)

    def test_playing_tab_never_held(self):
        async def go(lv):
            for _ in range(4):
                body, _ = await lv.playlist("c1", "v0", start="s1")
                self.assertIsNotNone(body)
                self.assertIsNotNone(lv.segment("c1", 100))
                lv._drop(lv.jobs["c1"], idle=True)
            self.assertFalse(lv.cold)
        self.run_in(go)

    def test_released_starts_not_counted(self):
        async def go(lv):
            for _ in range(3):  # quick zaps away before it played
                await lv.playlist("c1", "v0", start="s1")
                lv._drop(lv.jobs["c1"])
            body, _ = await lv.playlist("c1", "v0", start="s1")
            self.assertIsNotNone(body)
        self.run_in(go)

    def test_held_start_may_join_running_job(self):
        async def go(lv):
            for _ in range(2):
                await lv.playlist("c1", "v0", start="s1")
                lv._drop(lv.jobs["c1"], idle=True)
            await lv.playlist("c1", "v9", start="x")  # another viewer runs it
            body, _ = await lv.playlist("c1", "v0", start="s1")
            self.assertIsNotNone(body)  # no new upstream: allowed
        self.run_in(go)

    def test_limit(self):
        async def go(lv):
            with mock.patch.object(live, "MAX_LIVE", 2):
                self.assertIsNotNone((await lv.playlist("a", "p0"))[0])
                self.assertIsNotNone((await lv.playlist("b", "p1"))[0])
                self.assertIsNotNone((await lv.playlist("a", "p2"))[0])  # same channel, 2nd tile: one upstream
                body, why = await lv.playlist("c", "p3")
                self.assertIsNone(body)
                self.assertEqual({k: why[k] for k in ("reason", "max", "detail")}, {"reason": "limit", "max": 2, "detail": ""})
                self.assertEqual(sorted(h["uuid"] for h in why["holders"]), ["a", "b"])  # dev149: who holds the slots
                self.assertEqual(sorted(lv.jobs), ["a", "b"])  # nothing running was stopped
                # tile p1 zaps b -> c: its own old channel makes room (released, stopped before the new one)
                body, _ = await lv.playlist("c", "p1")
                self.assertIsNotNone(body)
                self.assertEqual(sorted(lv.jobs), ["a", "c"])
                self.assertTrue(next(j for j in FakeJob.made if j.uuid == "b").stopped)
        self.run_in(go)

    def test_limit_off(self):
        async def go(lv):
            with mock.patch.object(live, "MAX_LIVE", 0):
                for k in "abcd":
                    self.assertIsNotNone((await lv.playlist(k, "p" + k))[0])
        self.run_in(go)


def _ts(path, offset):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=size=160x120:rate=25", "-f", "lavfi", "-i", "sine", "-t", "6", "-c:v", "libx264",
                    "-g", "50", "-c:a", "aac", "-output_ts_offset", str(offset), "-f", "mpegts", str(path)],
                   check=True)
    return Path(path).read_bytes()


class Resp:
    def __init__(self, data):
        self.status_code, self.data, self.headers = 200, data, {}

    async def aiter_bytes(self):
        for k in range(0, len(self.data), 65536):
            yield self.data[k:k + 65536]

    async def aclose(self):
        pass


class StreamDc:
    def __init__(self, feeds):
        self.feeds = list(feeds)
        self.http = type("H", (), {"headers": {"user-agent": "zapp"}})()
        self.opens = 0

    async def open_stream(self, path, headers):
        self.opens += 1
        if not self.feeds:
            await asyncio.sleep(3600)
        return Resp(self.feeds.pop(0))

    async def get_json(self, path, **kw):
        return {"clients": []}

    async def post(self, path, **kw):
        return type("R", (), {"status_code": 200})()


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Reconnect(unittest.TestCase):
    def test_new_run_after_reconnect(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            a, b = _ts(tmp / "a.ts", 0), _ts(tmp / "b.ts", 5000)

            async def go():
                j = Remux(StreamDc([a, b]), "u1", tmp / "live", "t")
                with mock.patch.object(live, "LADDER", (0.2, 0.2, 0.2, 0.2)):
                    await j.start()
                    for _ in range(100):
                        await asyncio.sleep(0.1)
                        if len(j.discs) == 2 and j.plist.exists() and segs_of(j.plist.read_text()):
                            break
                    await asyncio.sleep(0.5)
                    text = j.plist.read_text() if j.plist.exists() else ""
                    out = _compose(text, 59, j.discs, j.past, j.head)
                    await j.stop()
                return j, out

            j, out = asyncio.run(go())
            got = segs_of(out)
            self.assertEqual(len(j.discs), 2)
            self.assertEqual(got, list(range(got[0], got[0] + len(got))))  # one sequence, no gap, no repeat
            self.assertIn(j.discs[1], got)
            lines = out.splitlines()
            i = lines.index(f"{j.discs[1]}.ts")
            self.assertIn("#EXT-X-DISCONTINUITY", lines[i - 3:i])
        finally:
            shutil.rmtree(tmp, True)


if __name__ == "__main__":
    unittest.main()
