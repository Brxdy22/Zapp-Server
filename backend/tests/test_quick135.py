"""dev135 quick start: Matroska quick probe (-seekable 0, short window, full probe on a gap), quick HLS input,
series stale-while-revalidate + cold Dispatcharr list, TMDB wait cap with a pending page body."""
import asyncio
import datetime
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from zapp import db, shows as zshows, tmdb as ztmdb
from zapp import vod as zvod
from zapp.shows import BLOCK_H, REFRESH_H, Shows

MKV = "matroska,webm"


def full(audio_ch=6, dur="100"):
    return {"format": {"format_name": MKV, "duration": dur, "bit_rate": "8000000"}, "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "width": 1920, "height": 1080},
        {"index": 1, "codec_type": "audio", "codec_name": "eac3", "channels": audio_ch}]}


class Proc:
    def __init__(self, out, rc=0):
        self.out, self.returncode = out, rc

    async def communicate(self):
        return self.out, b"boom" if self.returncode else b""


def probe_with(ext, answers):
    """Run Vod._probe with fake ffprobe answers (list of (dict, rc)); returns (info, argv list)."""
    args = []

    async def go():
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        v = zvod.Vod(None, conn, Path(tmp.name) / "vod", 0)
        it = iter(answers)

        async def exec_(*a, **kw):
            args.append(a)
            d, rc = next(it)
            return Proc(json.dumps(d).encode(), rc)

        src = SimpleNamespace(closed=False, status=200)

        async def drop():
            pass

        src._drop_cur = drop

        async def source(mid, v=""):
            return src

        async def meta(mid):
            return {"name": "X"}, {"account": 1, "ext": ext}

        v.source, v._meta = source, meta
        try:
            with mock.patch.object(zvod.asyncio, "create_subprocess_exec", exec_):
                return await v._probe(5)
        finally:
            v.reaper.cancel()
            conn.close()
            tmp.cleanup()

    return asyncio.run(go()), args


class QuickProbe(unittest.TestCase):
    def test_probe_ok(self):
        self.assertTrue(zvod._probe_ok(full()))
        self.assertFalse(zvod._probe_ok(full(audio_ch=None)))  # late audio: full probe
        self.assertFalse(zvod._probe_ok(full(dur="0")))
        d = full()
        d["streams"][0].pop("pix_fmt")
        self.assertFalse(zvod._probe_ok(d))
        self.assertFalse(zvod._probe_ok({}))

    def test_mkv_quick_one_run(self):
        info, args = probe_with("mkv", [(full(), 0)])
        self.assertEqual(len(args), 1)
        a = args[0]
        self.assertEqual(a[a.index("-seekable") + 1], "0")
        self.assertEqual(a[a.index("-probesize") + 1], "2000000")
        self.assertIn("chapter=start_time", a[a.index("-show_entries") + 1])  # skip marks still in the one run
        self.assertEqual(info["auto"], "remux")
        self.assertEqual(info["marks"], [])

    def test_mkv_incomplete_then_full(self):
        info, args = probe_with("mkv", [(full(audio_ch=None), 0), (full(), 0)])
        self.assertEqual(len(args), 2)
        self.assertNotIn("-seekable", args[1])
        self.assertNotIn("-probesize", args[1])
        self.assertEqual(info["audio"]["channels"], 6)

    def test_mkv_quick_fails_then_full(self):
        info, args = probe_with("mkv", [({}, 1), (full(), 0)])
        self.assertEqual(len(args), 2)
        self.assertEqual(info["video"]["codec"], "h264")

    def test_mp4_full_only(self):
        d = full()
        d["format"]["format_name"] = "mov,mp4,m4a,3gp,3g2,mj2"
        info, args = probe_with("mp4", [(d, 0)])
        self.assertEqual(len(args), 1)
        self.assertNotIn("-seekable", args[0])
        self.assertNotIn("-probesize", args[0])


class QuickHls(unittest.TestCase):
    def job(self, mode, start=0, fmt=MKV, persist=True):
        vod = SimpleNamespace(tmp=Path("/t"), port=1, key="k", persist=persist)
        return zvod.HlsJob(vod, SimpleNamespace(mid=7, name="x"), mode, {"format": fmt}, start)

    def test_flags(self):
        c = self.job("remux")._cmd("copy")
        i = c.index("-i")
        self.assertIn("-seekable", c[:i])
        self.assertIn("-probesize", c[:i])
        c = self.job("transcode")._cmd("libx264")
        i = c.index("-i")
        self.assertIn("-seekable", c[:i])
        self.assertNotIn("-probesize", c)  # transcode: analysis as before
        c = self.job("remux", start=3)._cmd("copy")
        self.assertNotIn("-seekable", c)  # a seek start needs the index
        self.assertIn("-probesize", c)
        c = self.job("remux", fmt="mov,mp4,m4a,3gp,3g2,mj2")._cmd("copy")
        self.assertNotIn("-seekable", c)
        c = self.job("remux", persist=False)._cmd("copy")  # recordings: unchanged
        self.assertNotIn("-seekable", c)
        self.assertNotIn("-probesize", c)


class FakeDc:
    def __init__(self, last=None, delay=0.0):
        self.calls = []
        self.last = last
        self.delay = delay
        self.air = "2020-01-08"

    async def get(self, path, params=None, **kw):
        self.calls.append((path, dict(params or {})))
        if self.delay:
            await asyncio.sleep(self.delay)
        req = httpx.Request("GET", "http://d" + path)
        n = len(self.calls)
        return httpx.Response(200, request=req, json={
            "name": "Show", "last_refreshed": self.last, "episodes": {"1": [
                {"id": 11, "uuid": "u11", "season_number": 1, "episode_number": 1, "air_date": "2020-01-01"},
                {"id": 12, "uuid": "u12", "season_number": 1, "episode_number": 2, "air_date": self.air,
                 "name": f"S01E02 - v{n}"}]}})


class Off:
    on = False


def mk(dc, tmdb=None):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, poster TEXT, tmdb_id INTEGER, eps INTEGER)")
    conn.execute("INSERT INTO series VALUES (5, NULL, NULL, 0)")
    return Shows(dc, conn, tmdb or Off(), None)


def iso(hours_ago):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours_ago)).isoformat()


class SeriesSwr(unittest.IsolatedAsyncioTestCase):
    async def test_cold_fresh_no_second_call(self):
        dc = FakeDc(last=iso(1))
        s = mk(dc)
        b = await s.details(5)
        self.assertEqual(dc.calls[0][1], {"refresh_interval": BLOCK_H})
        await asyncio.sleep(0)
        self.assertEqual(len(dc.calls), 1)
        self.assertFalse(b.pending)
        self.assertNotIn(b'"pending"', b.raw)

    async def test_cold_due_ended_series_quiet(self):
        dc = FakeDc(last=iso(REFRESH_H + 5))  # episodes aired 2020: not airing now
        s = mk(dc)
        b = await s.details(5)
        self.assertFalse(b.pending)
        self.assertIn(5, s.bg)  # refreshed in the background all the same
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertEqual(dc.calls[1][1], {"refresh_interval": REFRESH_H})
        self.assertNotIn("s5", s.bodies)  # list changed (v2): the body went, the next open shows it

    async def test_cold_due_background_then_pending_clears(self):
        dc = FakeDc(last=iso(REFRESH_H + 5))
        dc.air = datetime.date.today().isoformat()  # airing now
        s = mk(dc)
        b = await s.details(5)
        self.assertTrue(b.pending)
        self.assertIn(b'"pending":true', b.raw)
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertEqual(len(dc.calls), 2)
        self.assertEqual(dc.calls[1][1], {"refresh_interval": zshows.ACTIVE_H})
        self.assertNotIn(5, s.bg)
        b2 = await s.details(5)
        self.assertFalse(b2.pending)
        self.assertIn(b"v2", b2.raw)  # the refreshed list

    async def test_unknown_last_counts_as_due(self):
        dc = FakeDc(last=None)
        s = mk(dc)
        await s._info(5)
        self.assertIn(5, s.bg)

    async def test_stale_served_now_refresh_in_background(self):
        dc = FakeDc(last=iso(1))
        s = mk(dc)
        await s._info(5)
        s.infos[5] = (time.time() - zshows.INFO_TTL - 1, s.infos[5][1])
        dc.delay = 5  # a slow Dispatcharr never holds the page
        t = time.monotonic()
        out = await s._info(5)
        self.assertLess(time.monotonic() - t, 0.5)
        self.assertEqual(out["name"], "Show")
        self.assertIn(5, s.bg)
        self.assertFalse(s.bg[5])  # a plain revalidate: no pending page
        await asyncio.sleep(0.01)
        self.assertEqual(dc.calls[1][1], {"refresh_interval": REFRESH_H})
        # a second ask meanwhile starts nothing new
        await s._info(5)
        self.assertEqual(len(dc.calls), 2)

    async def test_backstop_wants_fresh(self):
        dc = FakeDc(last=iso(1))
        s = mk(dc)
        await s._info(5)
        s.infos[5] = (time.time() - zshows.INFO_TTL - 1, s.infos[5][1])
        await s._info(5, stale=False)
        self.assertEqual(dc.calls[1][1], {"refresh_interval": BLOCK_H})


class SlowTmdb(unittest.IsolatedAsyncioTestCase):
    def mk_tmdb(self, delay):
        t = ztmdb.Tmdb.__new__(ztmdb.Tmdb)
        t.on = True
        t.db = sqlite3.connect(":memory:")
        t.db.execute("CREATE TABLE cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL)")
        t.inflight, t.bodies = {}, {}
        t.catalog = None

        async def _tmdb(key, path, params, trim, ttl=ztmdb.TTL):
            await asyncio.sleep(delay)
            val = {"title": "T", "seasons": {}, "genres": ["Drama"], "status": "", "pop": 1}
            t.db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?)", (key, json.dumps(val), time.time()))
            return val

        t._tmdb = _tmdb
        return t

    async def test_cap_then_late_fill(self):
        tm = self.mk_tmdb(0.3)
        dc = FakeDc(last=iso(1))
        s = mk(dc, tm)
        s.db.execute("UPDATE series SET tmdb_id=77 WHERE id=5")
        with mock.patch.object(zshows, "TMDB_WAIT", 0.05):
            t0 = time.monotonic()
            b = await s.details(5)
            self.assertLess(time.monotonic() - t0, 0.25)
        self.assertTrue(b.pending)
        self.assertIn(b'"tmdb":false', b.raw)
        await asyncio.sleep(0.4)
        self.assertNotIn("s5", s.bodies)  # the late answer dropped the short body
        b2 = await s.details(5)
        self.assertFalse(b2.pending)
        self.assertIn(b'"tmdb":true', b2.raw)

    async def test_fast_tmdb_waits(self):
        tm = self.mk_tmdb(0.01)
        s = mk(FakeDc(last=iso(1)), tm)
        s.db.execute("UPDATE series SET tmdb_id=77 WHERE id=5")
        b = await s.details(5)
        self.assertFalse(b.pending)
        self.assertIn(b'"tmdb":true', b.raw)

    async def test_stale_tmdb_shown_while_refreshing(self):
        tm = self.mk_tmdb(0.3)
        old = {"title": "Old", "seasons": {}, "genres": ["Old"], "status": "", "pop": 1}
        tm.db.execute("INSERT INTO cache VALUES ('tmdb:tv:77', ?, ?)", (json.dumps(old), time.time() - 30 * 86400))
        s = mk(FakeDc(last=iso(1)), tm)
        s.db.execute("UPDATE series SET tmdb_id=77 WHERE id=5")
        with mock.patch.object(zshows, "TMDB_WAIT", 0.05):
            b = await s.details(5)
        self.assertFalse(b.pending)  # stale TMDB data on the page: no extra ask
        self.assertIn(b'"Old"', b.raw)
        await asyncio.sleep(0.4)


if __name__ == "__main__":
    unittest.main()
