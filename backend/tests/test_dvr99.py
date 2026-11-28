"""0.6-dev99 DVR stage S4: playback. In progress = Dispatcharr's event HLS through Zapp (playlist rewritten to Zapp's
segment route, Zapp's JWT only server side: no host, port or token reaches the browser; ENDLIST once stopped;
AAC passes through, other audio remuxed per segment). Finished = the MKV at /file/ (Range passed through) in a
second VOD pipeline (RecVod: own sessions, shared job cap, memory probe cache per file size, remux start flags,
cleanup on release / delete). Resume kind 'rec' (never in Continue watching / history). Kids: only kid OK rows,
403 otherwise; refusals for scheduled / failed / no file. Fake Dispatcharr (real client over httpx MockTransport
where auth matters), no network, account ids only."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx

from zapp import db, dvr, dvrplay, kids, main
from zapp import vod as zvod
from zapp.dispatcharr import Dispatcharr
from zapp.playback import Playback

import test_dvr97 as t97
import test_kids as tk

SECRET = "jwt-s3cret-for-dispatcharr-only"  # test-only
HOST = "http://127.0.0.1:9191"
NOW = int(time.time())


def pl_text(rid, n=3, end=False):
    """Dispatcharr's rewritten event playlist (absolute URLs, ?token= when the client used one)."""
    out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:4", "#EXT-X-MEDIA-SEQUENCE:0",
           "#EXT-X-PLAYLIST-TYPE:EVENT", "#EXT-X-INDEPENDENT-SEGMENTS"]
    for i in range(n):
        out += ["#EXTINF:4.000000,", f"{HOST}/api/channels/recordings/{rid}/hls/seg_{i:05d}.ts?token={SECRET}"]
    if end:
        out.append("#EXT-X-ENDLIST")
    return "\n".join(out) + "\n"


def ts_packets(stream_type):
    """A tiny TS start: PAT + PMT with one video and one audio stream of stream_type (live.ts_audio_tracks reads it)."""
    def pkt(pid, payload):
        p = bytes([0x47, 0x40 | (pid >> 8), pid & 0xFF, 0x10, 0x00]) + payload
        return p + b"\xff" * (188 - len(p))
    pat = bytes([0x00, 0xB0, 0x0D, 0x00, 0x01, 0xC1, 0x00, 0x00, 0x00, 0x01, 0xF0, 0x00]) + b"\0\0\0\0"
    es = bytes([0x1B, 0xE1, 0x00, 0xF0, 0x00, stream_type, 0xE1, 0x01, 0xF0, 0x00])
    body = bytes([0xE1, 0x00, 0xF0, 0x00]) + es
    sec = bytes([0x00, 0x01, 0xC1, 0x00, 0x00]) + body
    pmt = bytes([0x02, 0xB0, len(sec) + 4]) + sec + b"\0\0\0\0"
    return pkt(0, pat) + pkt(0x1000, pmt) + b"\x47\x01\x00\x10" + b"\0" * 184


class Upstream:
    """Dispatcharr over httpx.MockTransport: login, recordings list, /file/ (Range), /hls/. Records each request's
    path + Authorization."""

    def __init__(self):
        self.rows = {}
        self.hls = {}  # rid -> playlist text (None: HLS dir gone -> 302 to /file/)
        self.segs = {}  # (rid, name) -> bytes
        self.files = {}  # rid -> bytes (MKV)
        self.seen = []

    def __call__(self, req: httpx.Request):
        p = req.url.path
        self.seen.append((p, req.headers.get("authorization"), req.headers.get("range")))
        if p == "/api/accounts/token/":
            return httpx.Response(200, json={"access": SECRET, "refresh": "r"})
        if p == dvr.PATH:
            return httpx.Response(200, json=list(self.rows.values()))
        if req.headers.get("authorization") != f"Bearer {SECRET}":
            return httpx.Response(401)
        rid = int(p[len(dvr.PATH):].split("/")[0])
        if p.endswith("/file/"):
            data = self.files.get(rid)
            if data is None:
                return httpx.Response(302, headers={"location": f"{HOST}/api/channels/recordings/{rid}/hls/index.m3u8"})
            rng = req.headers.get("range")
            if rng:
                a, _, b = rng[6:].partition("-")
                a, b = int(a), int(b) if b else len(data) - 1
                return httpx.Response(206, stream=httpx.ByteStream(data[a:b + 1]), headers={
                    "content-range": f"bytes {a}-{b}/{len(data)}", "content-length": str(b - a + 1),
                    "content-type": "video/x-matroska"})
            return httpx.Response(200, stream=httpx.ByteStream(data), headers={"content-type": "video/x-matroska",
                                                                                "content-length": str(len(data))})
        if "/hls/" in p:
            name = p.rsplit("/hls/", 1)[1]
            if name == "index.m3u8":
                t = self.hls.get(rid)
                if t is None:
                    return httpx.Response(302, headers={"location": f"{HOST}/api/channels/recordings/{rid}/file/"})
                return httpx.Response(200, text=t, headers={"content-type": "application/x-mpegURL"})
            d = self.segs.get((rid, name))
            return httpx.Response(200, content=d) if d is not None else httpx.Response(404)
        return httpx.Response(404)


def row(rid, status, start=NOW - 600, end=NOW + 1800, kid=False, size=None, remux=None, **cp):
    props = {"zapp": {"kid_ok": kid}, "program": {"title": f"Show {rid}", "sub_title": "Part 1"},
             "file_path": f"/data/recordings/x{rid}.mkv", "_hls_dir": f"/data/recordings/.dvr_{rid}_hls", **cp}
    if status:
        props["status"] = status
    if size is not None:
        props["bytes_written"] = size
    if remux is not None:
        props["remux_success"] = remux
    return {"id": rid, "channel": 7, "start_time": dvr.iso(start), "end_time": dvr.iso(end), "task_id": SECRET,
            "custom_properties": props}


def client(up):
    return Dispatcharr(HOST, "svc", "pw", transport=httpx.MockTransport(up))


def arun(co):
    return asyncio.run(co)


class Rewrite(unittest.TestCase):
    def test_rewrite_no_host_no_token(self):
        out = dvrplay.rewrite(pl_text(5), False, "?v=ab12").decode()
        self.assertNotIn("127.0.0.1", out)
        self.assertNotIn(SECRET, out)
        self.assertNotIn("token", out)
        self.assertEqual([l for l in out.splitlines() if not l.startswith("#")],
                         [f"hls/live/seg_{i:05d}.ts?v=ab12" for i in range(3)])
        self.assertNotIn("#EXT-X-ENDLIST", out)  # in progress: the tail is live
        self.assertIn("#EXT-X-PLAYLIST-TYPE:EVENT", out)  # seekable from the start

    def test_endlist_once_ended_and_odd_lines(self):
        out = dvrplay.rewrite(pl_text(5), True).decode()
        self.assertTrue(out.rstrip().endswith("#EXT-X-ENDLIST"))
        self.assertEqual(dvrplay.rewrite(pl_text(5, end=True), True).decode().count("#EXT-X-ENDLIST"), 1)
        bad = "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"http://x/k\"\n#EXTINF:4,\n../../etc/passwd\n#EXTINF:4,\nseg_1.ts\n"
        out = dvrplay.rewrite(bad, False).decode()
        self.assertNotIn("URI=", out)
        self.assertNotIn("passwd", out)
        self.assertEqual(out.count("#EXTINF"), 1)  # the dropped line's EXTINF went with it
        self.assertIn("hls/live/seg_1.ts", out)


class Live(unittest.TestCase):
    def test_playlist_and_segments_server_side_auth(self):
        up = Upstream()
        up.hls[5] = pl_text(5)
        aac = ts_packets(0x0F) + b"A" * 1000
        up.segs[(5, "seg_00000.ts")] = aac

        async def go():
            dc = client(up)
            rl = dvrplay.RecLive(dc)
            pl = (await rl.playlist(5, False, "?v=x")).decode()
            again = (await rl.playlist(5, False, "?v=x")).decode()  # memo: one upstream read per PL_TTL
            seg = await rl.segment(5, "seg_00000.ts")
            self.assertIsNone(await rl.segment(5, "../index.m3u8"))  # never a path out of the HLS dir
            self.assertIsNone(await rl.segment(5, "seg_00099.ts"))  # upstream 404
            await dc.close()
            return pl, again, seg

        pl, again, seg = arun(go())
        self.assertEqual(pl, again)
        self.assertNotIn(SECRET, pl)
        self.assertEqual(seg, aac)  # AAC: passed through as it is (no ffmpeg)
        hls = [s for s in up.seen if "/hls/" in s[0]]
        self.assertEqual(sum(1 for s in hls if s[0].endswith("index.m3u8")), 1)
        self.assertTrue(all(a == f"Bearer {SECRET}" for _, a, _ in hls))  # Zapp's JWT, server side only

    def test_non_aac_audio_remuxed_per_segment(self):
        up = Upstream()
        up.segs[(6, "seg_00000.ts")] = ts_packets(0x81) + b"x" * 500  # AC-3
        calls = []

        async def go():
            rl = dvrplay.RecLive(client(up))

            async def fix(data):
                calls.append(len(data))
                return b"fixed"
            rl._fix = fix
            a = await rl.segment(6, "seg_00000.ts")
            b = await rl.segment(6, "seg_00000.ts")  # cached: no second remux
            await rl.dc.close()
            return a, b, rl.aac[6]

        a, b, flag = arun(go())
        self.assertEqual((a, b, flag, len(calls)), (b"fixed", b"fixed", False, 1))

    def test_gone_hls_is_none(self):
        up = Upstream()  # no playlist: Dispatcharr redirects to the MKV (HLS dir deleted after its remux)

        async def go():
            rl = dvrplay.RecLive(client(up))
            r = await rl.playlist(9, True)
            await rl.dc.close()
            return r
        self.assertIsNone(arun(go()))

    def test_memory_prune_locks_and_aac(self):
        """dev105: RecLive keeps per-recording locks / audio flags bounded; forget() (recording ended / deleted)
        drops them."""
        rl = dvrplay.RecLive(None)
        for rid in range(500):
            if rid not in rl.locks and len(rl.locks) >= dvrplay.KEEP_IDS:
                rl.prune()
            rl.locks.setdefault(rid, asyncio.Lock())
            rl.aac[rid] = True
            if len(rl.aac) > dvrplay.KEEP_IDS:
                rl.prune()
        self.assertLessEqual(len(rl.locks), dvrplay.KEEP_IDS)
        self.assertLessEqual(len(rl.aac), dvrplay.KEEP_IDS + 1)
        rl.pl[7] = (0, "x")
        rl.locks[7] = asyncio.Lock()
        rl.aac[7] = False
        rl.prune()
        self.assertIn(7, rl.locks)  # still read (playlist memo): kept
        rl.forget(7)
        self.assertNotIn(7, rl.locks)
        self.assertNotIn(7, rl.aac)
        self.assertNotIn(7, rl.pl)


class FakeProc:
    def __init__(self):
        self.returncode = None

    def send_signal(self, sig):
        pass

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    async def wait(self):
        return self.returncode


INFO = {"auto": "remux", "duration": 1800.0, "format": "matroska,webm", "tracks": {"audio": [{"i": 0}], "subs": []},
        "video": {"codec": "h264"}, "audio": {"codec": "ac3"}, "probe_ms": 40}


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.up = Upstream()
        self.up.rows[5] = row(5, "completed", NOW - 4000, NOW - 2000, size=1000, remux=True)
        self.up.files[5] = bytes(range(256)) * 40

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def mk(self, dc):
        d = dvr.Dvr(dc, "/nonexistent", ttl=0)
        rv = dvrplay.RecVod(dc, self.conn, Path(self.tmp.name) / "vod" / "rec", 0, d.get)
        return d, rv

    def test_range_passes_through_and_no_provider_session(self):
        async def go():
            dc = client(self.up)
            d, rv = self.mk(dc)
            await rv.source("r5")
            st, h, body = await rv.proxy("r5", "bytes=100-199", False)
            got = b"".join([c async for c in body])
            st2, _, body2 = await rv.proxy("r5", None, False)
            n = len(b"".join([c async for c in body2]))
            await rv.close()
            await dc.close()
            return st, h, got, st2, n

        st, h, got, st2, n = arun(go())
        self.assertEqual((st, h["Content-Range"], h["Content-Type"]), (206, "bytes 100-199/10240", "video/x-matroska"))
        self.assertEqual(got, self.up.files[5][100:200])
        self.assertEqual((st2, n), (200, 10240))
        paths = [p for p, _, _ in self.up.seen]
        self.assertIn(("/api/channels/recordings/5/file/", f"Bearer {SECRET}", "bytes=100-199"), self.up.seen)
        self.assertFalse(any(p.startswith(("/proxy/vod/", "/api/vod/")) for p in paths))  # no provider VOD session

    def test_no_mkv_redirect_is_not_followed(self):
        self.up.files.pop(5)

        async def go():
            dc = client(self.up)
            d, rv = self.mk(dc)
            await rv.source("r5")
            st, _, body = await rv.proxy("r5", "bytes=0-", False)
            await rv.close()
            await dc.close()
            return st, body
        st, body = arun(go())
        self.assertEqual((st, body), (502, None))
        self.assertFalse(any(p.endswith("index.m3u8") for p, _, _ in self.up.seen))

    def test_remux_flags_cache_caps_and_cleanup(self):
        started = []

        async def fake_run(job):
            job.dir.mkdir(parents=True)
            job.proc = FakeProc()
            started.append(job)
            (job.dir / f"{job.start}.ts").write_bytes(b"ts")

        async def probe(self_, mid, v=""):
            await self_.source(mid, v)
            return dict(INFO, id=mid)

        async def go():
            dc = client(self.up)
            d, rv = self.mk(dc)
            other = zvod.Vod(dc, self.conn, Path(self.tmp.name) / "vod2", 0)
            rv.peers, other.peers = [other], [rv]
            old = zvod.HlsJob.run, zvod.Vod._probe, zvod.MAX_JOBS
            zvod.HlsJob.run, zvod.Vod._probe = fake_run, probe
            try:
                i1 = await rv.info("r5")
                i2 = await rv.info("r5")  # memory cache, no second probe
                self.assertIs(i1, i2)
                self.assertEqual(i1["rsize"], 1000)
                self.assertIsNone(self.conn.execute("SELECT 1 FROM cache WHERE key LIKE 'vodinfo:r%'").fetchone())
                f = await rv.segment("r5", "remux", 0)
                self.assertTrue(f.is_file())
                job = started[0]
                cmd = job._cmd("copy")
                self.assertIn("/api/vod/src/r5?k=" + rv.key, " ".join(cmd))
                self.assertEqual(cmd[cmd.index("-c:v") + 1], "copy")
                self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
                self.assertNotIn("-ss", cmd)  # start at 0: no seek
                f = await rv.segment("r5", "remux", 200)  # far seek: a new job at 200 with -ss + keyframe snap
                cmd = started[-1]._cmd("copy")
                self.assertEqual(cmd[cmd.index("-ss") + 1], str(200 * zvod.SEG))
                self.assertIn("-noaccurate_seek", cmd)
                self.assertEqual(len(rv.jobs), 1)
                # the movie pipeline's cap counts recording jobs (one VOD_MAX_JOBS for both)
                zvod.MAX_JOBS = 1
                with self.assertRaises(zvod.Overloaded):
                    other._room_for_job(7, "remux")
                zvod.MAX_JOBS = old[2]
                jd = started[-1].dir
                await rv.release("r5")
                self.assertFalse(rv.jobs or rv.sources)
                self.assertFalse(jd.exists())  # tmpfs segments gone with the job
                # size changed (an interrupted recording resumed): probed again
                await rv.info("r5")
                self.up.rows[5]["custom_properties"]["bytes_written"] = 2000
                self.up.rows[5]["custom_properties"].pop("remux_success")
                i3 = await rv.info("r5")
                self.assertIsNot(i3, i1)
                self.assertEqual(i3["rsize"], 2000)
                await rv.segment("r5", "remux", 0)
                jd = started[-1].dir
                await rv.forget("r5")  # delete path
                self.assertFalse(jd.exists() or rv.jobs or rv.mem)
            finally:
                zvod.HlsJob.run, zvod.Vod._probe, zvod.MAX_JOBS = old
                await other.close()
                await rv.close()
                await dc.close()
        arun(go())


class Resume(unittest.TestCase):
    def test_kind_rec_stays_out_of_titles(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            from test_history import FakeStats
            fs = FakeStats(Path(tmp.name) / "z.db")
            rv = SimpleNamespace(sources={"r5": SimpleNamespace(name="Show 5")})
            fs.s = SimpleNamespace(recvod=rv, vod=SimpleNamespace(sources={5: SimpleNamespace(name="Movie Five")}))
            pb = Playback(fs)
            pb.report("rec", 5, None, 600.0, 3600.0)
            pb.report("movie", 5, None, 900.0, 6000.0)
            self.assertEqual(pb.resume_of("rec", 5), {"pos": 600, "dur": 3600})
            names = dict(((k, i), n) for k, i, n in fs.conn.execute("SELECT kind, item, name FROM resume"))
            self.assertEqual(names, {("rec", 5): "Show 5", ("movie", 5): "Movie Five"})  # never the movie's name
            kinds = {r[0] for r in pb._merged()}
            self.assertEqual(kinds, {"movie"})  # Continue watching / played / history never list a recording
            pb.drop_rec(5)
            self.assertIsNone(pb.resume_of("rec", 5))
            self.assertIsNotNone(pb.resume_of("movie", 5))
            fs.conn.close()
        finally:
            tmp.cleanup()


class Routes(unittest.TestCase):
    KEYS, add, setup_kid = tk.Routes.KEYS, tk.Routes.add, tk.Routes.setup_kid

    def setUp(self):
        tk.Routes.setUp(self)
        st = main._inner.state
        self.up = up = Upstream()
        up.rows = {5: row(5, "recording"), 6: row(6, "completed", NOW - 4000, NOW - 2000, kid=True, size=900, remux=True),
                   7: row(7, None, NOW + 600, NOW + 1800), 8: row(8, "failed", NOW - 4000, NOW - 2000),
                   9: row(9, "stopped", NOW - 4000, NOW - 2000, size=0, remux=False),
                   10: row(10, "stopped", NOW - 900, NOW + 900, size=5000, remux=False)}
        up.hls[5] = pl_text(5)
        up.hls[10] = pl_text(10, 2)
        up.segs[(5, "seg_00001.ts")] = ts_packets(0x0F)
        up.files[6] = b"m" * 4096
        self.dc = client(up)
        st.dvr = dvr.Dvr(self.dc, "/nonexistent", ttl=0)
        loop = asyncio.new_event_loop()  # Vod starts its reaper task: build it on a loop, then stop that task

        async def mk():
            return dvrplay.RecVod(self.dc, self.conn, Path(self.tmp.name) / "vod" / "rec", 0, st.dvr.get)
        st.recvod = loop.run_until_complete(mk())
        st.recvod.reaper.cancel()
        loop.run_until_complete(asyncio.sleep(0))
        loop.close()
        st.reclive = dvrplay.RecLive(self.dc)
        st.playback = SimpleNamespace(_changed=lambda: None, resume_of=lambda k, i, p: {"pos": 60, "dur": 600}
                                      if (k, i) == ("rec", 6) else None,
                                      report=lambda *a: self.reports.append(a), drop_rec=lambda r: self.drops.append(r))
        self.reports, self.drops = [], []
        st.dvrguard = None
        self.started = []

        async def fake_run(job):
            job.dir.mkdir(parents=True)
            job.proc = FakeProc()
            self.started.append(job)
            (job.dir / f"{job.start}.ts").write_bytes(b"seg")

        async def probe(self_, mid, v=""):
            await self_.source(mid, v)
            st, _, body = await self_.proxy(mid, "bytes=0-", False, v)  # like ffprobe: the file must answer
            if body is None:
                raise RuntimeError(f"probe failed {st}")
            await body.aclose()
            return dict(INFO, id=mid)
        self.old = zvod.HlsJob.run, zvod.Vod._probe
        zvod.HlsJob.run, zvod.Vod._probe = fake_run, probe

    def tearDown(self):
        zvod.HlsJob.run, zvod.Vod._probe = self.old
        for x in ("dvr", "recvod", "reclive", "dvrguard"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tk.Routes.tearDown(self)

    def test_in_progress_info_play_segment(self):
        i = self.c.get("/api/dvr/5/info?v=ab")
        self.assertEqual(i.status_code, 200, i.text)
        d = i.json()
        self.assertEqual((d["live"], d["auto"], d["ended"], d["name"]), (True, "live", False, "Show 5 · Part 1"))
        self.assertAlmostEqual(d["duration"], 600, delta=120)  # fixture start set at import; the suite runs ~40 s
        self.assertEqual(d["rec"]["status"], "recording")
        p = self.c.get("/api/dvr/5/play?mode=auto&v=ab")
        self.assertEqual((p.status_code, p.headers["x-zapp-mode"]), (200, "live"))
        self.assertIn("hls/live/seg_00001.ts?v=ab", p.text)
        for t in (i.text, p.text):
            self.assertNotIn(SECRET, t)
            self.assertNotIn("9191", t)
            self.assertNotIn("/data/", t)
        s = self.c.get("/api/dvr/5/hls/live/seg_00001.ts?v=ab")
        self.assertEqual((s.status_code, s.headers["content-type"]), (200, "video/mp2t"))
        self.assertEqual(self.c.get("/api/dvr/5/hls/live/nope.ts").status_code, 404)
        self.assertFalse(self.started)  # in progress: no ffmpeg job

    def test_finished_plays_remux_with_resume(self):
        i = self.c.get("/api/dvr/6/info?v=ab").json()
        self.assertEqual((i["live"], i["auto"], i["resume"], i["id"]), (False, "remux", {"pos": 60, "dur": 600}, 6))
        self.assertNotIn("rsize", i)
        p = self.c.get("/api/dvr/6/play?mode=auto&v=ab&t=60")
        self.assertEqual((p.status_code, p.headers["x-zapp-mode"]), (200, "remux"))
        self.assertIn("#EXT-X-PLAYLIST-TYPE:VOD", p.text)
        self.assertIn("hls/remux/0.ts?v=ab", p.text)
        self.assertEqual(self.started[0].start, 9)  # warm start at the resume spot (t=60 s -> segment 9)
        s = self.c.get("/api/dvr/6/hls/remux/9.ts?v=ab")
        self.assertEqual((s.status_code, s.content), (200, b"seg"))
        self.assertEqual(self.c.post("/api/dvr/6/resume", json={"pos": 120, "dur": 1800}).status_code, 204)
        self.assertEqual(self.reports[-1][:5], ("rec", 6, None, 120.0, 1800.0))
        self.assertEqual(self.c.post("/api/dvr/6/resume", json={"pos": 9999, "dur": 1800}).status_code, 400)
        self.assertEqual(self.c.post("/api/dvr/6/release?v=ab").status_code, 204)
        self.assertFalse(main._inner.state.recvod.jobs)

    def test_stopped_without_mkv_plays_its_hls_ended(self):
        d = self.c.get("/api/dvr/10/info").json()
        self.assertEqual((d["live"], d["ended"]), (True, True))
        p = self.c.get("/api/dvr/10/play?mode=auto")
        self.assertTrue(p.text.rstrip().endswith("#EXT-X-ENDLIST"))
        self.up.hls.pop(10)  # HLS dir gone (Dispatcharr's remux done): ask /info again
        main._inner.state.reclive.forget(10)
        r = self.c.get("/api/dvr/10/play?mode=live")
        self.assertEqual((r.status_code, r.json()["reason"]), (404, "done"))

    def test_refusals(self):
        for rid, reason in ((7, "notyet"), (8, "failed"), (9, "nofile")):
            for path in ("info", "play"):
                r = self.c.get(f"/api/dvr/{rid}/{path}")
                self.assertEqual((r.status_code, r.json()["reason"]), (409, reason), (rid, path))
        self.assertEqual(self.c.get("/api/dvr/77/info").status_code, 404)
        self.assertEqual(self.c.get("/api/dvr/5/play?mode=bogus").status_code, 400)
        self.assertEqual(self.c.get("/api/vod/src/r6?k=wrong").status_code, 403)

    def test_kids_only_kid_ok(self):
        self.setup_kid()
        h = {"X-Zapp-Profile": str(self.kid)}
        for path in ("info", "play", "hls/live/seg_00001.ts", "hls/remux/0.ts"):
            r = self.c.get(f"/api/dvr/5/{path}", headers=h)
            self.assertEqual(r.status_code, 403, path)  # not kid OK
        self.assertEqual(self.c.post("/api/dvr/5/resume", json={"pos": 1, "dur": 9}, headers=h).status_code, 403)
        self.assertEqual(self.c.get("/api/dvr/6/info", headers=h).status_code, 200)  # kid OK row plays
        self.assertEqual(self.c.get("/api/dvr/6/play", headers=h).status_code, 200)
        for m, p in (("POST", "/api/dvr/6/stop"), ("DELETE", "/api/dvr/6"), ("GET", "/api/dvr/status")):
            self.assertEqual(self.c.request(m, p, headers=h).status_code, 403, p)
        self.assertTrue(kids.DVR_KID_PLAY.match("/api/dvr/6/hls/remux/3.ts"))
        self.assertFalse(kids.DVR_KID_PLAY.match("/api/dvr/6/kid"))

    def test_delete_cleans_playback(self):
        self.c.get("/api/dvr/6/play?mode=auto&v=ab")
        jd = self.started[0].dir
        self.up.rows.pop(6)

        async def nodel(path, **kw):
            return SimpleNamespace(status_code=204)
        self.dc.delete = nodel  # fake path only: never a real recording
        r = self.c.delete("/api/dvr/6")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.drops, [6])
        self.assertFalse(jd.exists() or main._inner.state.recvod.jobs)

    def test_media_paths(self):
        from zapp import devices
        self.assertTrue(devices.is_media("/api/dvr/5/play"))
        self.assertTrue(devices.is_media("/api/dvr/5/hls/live/seg_00001.ts"))
        self.assertFalse(devices.is_media("/api/dvr/recordings"))
