"""Many VODs at once (0.6-dev69): no title stops another, two players of one title get their own sessions,
a full account is skipped for a new play (none free: SourceBusy, nothing running stops), ffmpeg job caps.
No network."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from zapp import db, vod as zvod
from zapp.settings import Settings
from zapp.sources import Sources, _slots
from zapp.vod import Overloaded, SourceBusy, ok_viewer

from test_sources import FakeDc, FakeShows, rel


class Dc(FakeDc):
    async def post(self, path, **kw):
        self.calls.append(("post", path))


def setup(limits=(2, 2)):
    tmp = tempfile.TemporaryDirectory()
    conn = db.connect(Path(tmp.name))
    st = Settings(conn)
    data = {"/api/m3u/accounts/": [{"id": 1, "name": "A", "server_url": "http://one.invalid", "max_streams": limits[0]},
                                   {"id": 2, "name": "B", "server_url": "http://two.invalid", "max_streams": limits[1]}]}
    for m in (5, 6, 7, 8):
        data[f"/api/vod/movies/{m}/"] = {"id": m, "uuid": f"u{m}", "name": f"Movie {m}"}
        data[f"/api/vod/movies/{m}/providers/"] = [rel(1), rel(2)]
    dc = Dc(data)
    v = zvod.Vod(dc, conn, Path(tmp.name) / "vod", 0)
    s = Sources(dc, st, FakeShows({}), v)
    return v, s, tmp, conn


def run(f):
    async def go():
        v, s, tmp, conn = setup()
        try:
            await s.accounts()  # limits
            await f(v, s)
        finally:
            await v.close()
            conn.close()
            tmp.cleanup()
    asyncio.run(go())


class Multi(unittest.TestCase):
    def test_titles_do_not_stop_each_other(self):
        async def f(v, s):
            a = await v.source(5, "web")
            b = await v.source(6, "tv")
            self.assertFalse(a.closed or b.closed)
            self.assertEqual(set(v.sources), {5, 6})
            await v.release(6, "tv")
            self.assertFalse(a.closed)
            self.assertEqual(set(v.sources), {5})
        run(f)

    def test_same_title_two_viewers(self):
        async def f(v, s):
            a = await v.source(5, "web")
            b = await v.source(5, "tv")
            self.assertIsNot(a, b)
            self.assertEqual(set(v.sources), {5, (5, "tv")})
            self.assertIs(await v.source(5, "web"), a)
            self.assertIs(await v.source(5, "tv"), b)
            await v.release(5, "web")  # owner leaves: the second player keeps its session
            self.assertFalse(b.closed)
            self.assertIs(v.session(5, "tv"), b)
            await v.release(5, "nobody")  # unknown viewer: nothing stops
            self.assertFalse(b.closed)
        run(f)

    def test_concurrent_open_one_session(self):
        async def f(v, s):
            a, b = await asyncio.gather(v.source(5, "web"), v.source(5, "web"))
            self.assertIs(a, b)
            c, d = await asyncio.gather(v.source(6, "x"), v.source(6, "y"))
            self.assertIsNot(c, d)
        run(f)

    def test_full_account_moves_new_play(self):
        async def f(v, s):
            await v.source(5, "a")
            await v.source(6, "b")  # account 1 now has 2 of 2
            self.assertTrue(v.full(1))
            await v.room(7, "c")
            self.assertEqual(v.meta[7][1]["account"], 2)
            self.assertEqual((await v.source(7, "c")).account, 2)
            self.assertEqual(len(v.sources), 3)  # nothing stopped
        run(f)

    def test_all_full_busy_nothing_stops(self):
        async def f(v, s):
            for m, w in ((5, "a"), (6, "b")):
                await v.source(m, w)
            await v.room(7, "c")
            await v.source(7, "c")
            await v.room(8, "d")
            await v.source(8, "d")  # 2 + 2: every slot used
            with self.assertRaises(SourceBusy):
                await v.room(5, "e")
            self.assertEqual(len(v.sources), 4)
            self.assertFalse(any(x.closed for x in v.sources.values()))
        run(f)

    def test_job_cap(self):
        async def f(v, s):
            class J:
                def __init__(self, mode):
                    self.mode, self.stopping, self.running, self.proc = mode, False, True, object()
            v._enc = "libx264"
            v.jobs = {1: J("transcode"), 2: J("transcode")}
            with self.assertRaises(Overloaded):
                v._room_for_job(3, "transcode")
            v._room_for_job(3, "remux")
            v._room_for_job(1, "transcode")  # its own job (a seek) never counts twice
            v.jobs = {i: J("remux") for i in range(zvod.MAX_JOBS)}
            with self.assertRaises(Overloaded):
                v._room_for_job("x", "remux")
            v.jobs = {}
        run(f)

    def test_slots_and_viewer(self):
        self.assertEqual(_slots({"max_streams": 2}), 2)
        self.assertEqual(_slots({"max_streams": 0}), 0)
        self.assertEqual(_slots({"profiles": [{"max_streams": 2}, {"max_streams": 1}]}), 3)
        self.assertEqual(_slots({"profiles": [{"max_streams": 2}, {"max_streams": 0}]}), 0)
        self.assertEqual(_slots({"profiles": [{"max_streams": 2}, {"max_streams": 5, "is_active": False}]}), 2)
        self.assertEqual(ok_viewer("ab12cd"), "ab12cd")
        for bad in (None, "", "a/b", "x" * 30, "é"):
            self.assertEqual(ok_viewer(bad), "")


if __name__ == "__main__":
    unittest.main()
