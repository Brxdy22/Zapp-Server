"""Audio track + subtitle picker: ffprobe track list, TS PMT audio tracks, language match, VOD
playlist/ffmpeg args with an audio choice + WebVTT sidecars, sidecar reads, routes. No network."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import main
from zapp.live import Live, Remux, lang_match, ts_audio_tracks, ts_audio_type
from zapp.vod import HlsJob, Vod, tracks_of

STREAMS = [
    {"index": 0, "codec_type": "video", "codec_name": "h264", "disposition": {"default": 1}, "tags": {}},
    {"index": 1, "codec_type": "audio", "codec_name": "ac3", "channels": 6,
     "disposition": {"default": 1, "forced": 0}, "tags": {"language": "ENG"}},
    {"index": 2, "codec_type": "audio", "codec_name": "aac", "channels": 2,
     "disposition": {"default": 0}, "tags": {"language": "spa", "title": "Spanish"}},
    {"index": 3, "codec_type": "audio", "codec_name": "aac", "tags": {"language": "und"}},
    {"index": 4, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "eng"}},
    {"index": 5, "codec_type": "subtitle", "codec_name": "subrip", "disposition": {"default": 0, "forced": 1},
     "tags": {"LANGUAGE": "spa", "title": "Forced"}},
    {"index": 6, "codec_type": "data", "codec_name": "bin_data"},
    {"index": 7, "codec_type": "subtitle", "codec_name": "mov_text"},
]


class TracksOf(unittest.TestCase):
    def test_tracks(self):
        t = tracks_of(STREAMS)
        self.assertEqual(t["audio"], [
            {"i": 0, "codec": "ac3", "channels": 6, "lang": "eng", "title": "", "default": True},
            {"i": 1, "codec": "aac", "channels": 2, "lang": "spa", "title": "Spanish", "default": False},
            {"i": 2, "codec": "aac", "channels": None, "lang": "", "title": "", "default": False},
        ])
        self.assertEqual(t["subs"], [
            {"i": 0, "codec": "hdmv_pgs_subtitle", "lang": "eng", "title": "", "default": False, "forced": False,
             "text": False},
            {"i": 1, "codec": "subrip", "lang": "spa", "title": "Forced", "default": False, "forced": True,
             "text": True},
            {"i": 2, "codec": "mov_text", "lang": "", "title": "", "default": False, "forced": False, "text": True},
        ])

    def test_empty(self):
        self.assertEqual(tracks_of([]), {"audio": [], "subs": []})


# ---------- MPEG-TS PMT ----------
def _pkt(pid: int, section: bytes) -> bytes:
    p = bytes([0x47, 0x40 | (pid >> 8), pid & 0xFF, 0x10, 0x00]) + section
    return p + b"\xff" * (188 - len(p))


def _pat(pmt_pid: int) -> bytes:
    body = b"\x00\x01\xc1\x00\x00" + bytes([0x00, 0x01, 0xE0 | (pmt_pid >> 8), pmt_pid & 0xFF])
    slen = len(body) + 4
    return _pkt(0, bytes([0x00, 0xB0 | (slen >> 8), slen & 0xFF]) + body + b"\0\0\0\0")


def _lang(code: bytes) -> bytes:
    return bytes([0x0A, 4]) + code + b"\x00"


def _pmt(pid: int, es: list) -> bytes:
    loop = b""
    for st, epid, desc in es:
        loop += bytes([st, 0xE0 | (epid >> 8), epid & 0xFF, 0xF0 | (len(desc) >> 8), len(desc) & 0xFF]) + desc
    body = b"\x00\x01\xc1\x00\x00" + b"\xe1\x00" + b"\xf0\x00" + loop
    slen = len(body) + 4
    return _pkt(pid, bytes([0x02, 0xB0 | (slen >> 8), slen & 0xFF]) + body + b"\0\0\0\0")


NULL = _pkt(0x1FFF, b"")


class TsTracks(unittest.TestCase):
    def test_two_audio(self):
        buf = _pat(0x100) + _pmt(0x100, [
            (0x1B, 0x101, b""),  # H.264
            (0x0F, 0x102, _lang(b"ENG")),  # AAC
            (0x06, 0x103, b"\x6a\x01\x00" + _lang(b"spa")),  # AC3 in private data
            (0x06, 0x104, _lang(b"deu")),  # private, no audio descriptor (subtitles/teletext)
            (0x81, 0x105, _lang(b"und")),
        ]) + NULL
        self.assertEqual(ts_audio_tracks(buf), [{"type": 0x0F, "lang": "eng"}, {"type": 0x06, "lang": "spa"},
                                                {"type": 0x81, "lang": ""}])
        self.assertEqual(ts_audio_type(buf), 0x0F)

    def test_no_audio_and_not_yet(self):
        buf = _pat(0x100) + _pmt(0x100, [(0x1B, 0x101, b"")]) + NULL
        self.assertEqual(ts_audio_tracks(buf), [])
        self.assertEqual(ts_audio_type(buf), 0)
        self.assertIsNone(ts_audio_tracks(_pat(0x100) + NULL))
        self.assertIsNone(ts_audio_type(_pat(0x100) + NULL))
        self.assertIsNone(ts_audio_tracks(b""))


class LangMatch(unittest.TestCase):
    def test_match(self):
        for a, b in (("en", "eng"), ("eng", "en"), ("es", "spa"), ("de", "ger"), ("de", "deu"), ("ger", "deu"),
                     ("fr", "fre"), ("fr", "fra"), ("nl", "dut"), ("zh", "chi"), ("xyz", "xyz"), ("EN", "eng")):
            self.assertTrue(lang_match(a, b), (a, b))
        for a, b in (("en", "spa"), ("de", "fra"), ("", "eng"), ("en", ""), ("", "")):
            self.assertFalse(lang_match(a, b), (a, b))

    def test_pick(self):
        tr = [{"type": 0x0F, "lang": "eng"}, {"type": 0x81, "lang": "spa"}]
        r = Remux.__new__(Remux)
        for want, lang, exp in ((None, "", 0), (None, "es", 1), (None, "fr", 0), (1, "en", 1), (5, "es", 1),
                                (5, "", 0)):
            r.want_audio, r.lang = want, lang
            self.assertEqual(r._pick(tr), exp, (want, lang))
        self.assertEqual(r._pick([]), 0)


class LiveTracks(unittest.TestCase):
    def test_tracks(self):
        lv = Live.__new__(Live)
        lv.jobs = {}
        self.assertEqual(lv.tracks("u"), {"audio": None, "tracks": None})
        lv.jobs["u"] = SimpleNamespace(tracks=None, audio=None)
        self.assertEqual(lv.tracks("u"), {"audio": None, "tracks": None})
        lv.jobs["u"] = SimpleNamespace(tracks=[{"type": 15, "lang": ""}], audio=0)
        self.assertEqual(lv.tracks("u"), {"audio": 0, "tracks": [{"type": 15, "lang": ""}]})


# ---------- VOD ----------
class Playlist(unittest.TestCase):
    def test_audio_query(self):
        info = {"duration": 13}
        p0 = Vod.playlist(info, "remux").decode()
        self.assertIn("hls/remux/0.ts\n", p0)
        self.assertNotIn("?a=", p0)
        p2 = Vod.playlist(info, "transcode", 2).decode()
        self.assertEqual([ln for ln in p2.split("\n") if ln and not ln.startswith("#")],
                         ["hls/transcode/0.ts?a=2", "hls/transcode/1.ts?a=2", "hls/transcode/2.ts?a=2"])


class Cmd(unittest.TestCase):
    def _job(self, mode, info, start=0, audio=0):
        vod = SimpleNamespace(tmp=Path("/t"), port=1, key="k")
        src = SimpleNamespace(mid=7, name="x")
        return HlsJob(vod, src, mode, info, start, audio)

    def test_maps_and_vtt(self):
        info = {"video": {"height": 720}, "tracks": tracks_of(STREAMS)}
        j = self._job("transcode", info, 3, 1)
        cmd = j._cmd("libx264")
        self.assertIn("0:a:1?", cmd)
        self.assertNotIn("0:a:0?", cmd)
        hls = cmd.index(str(j.dir / "out.m3u8"))
        tail = cmd[hls + 1:]
        self.assertEqual(tail, [
            "-map", "0:s:1", "-c:s", "webvtt", "-flush_packets", "1", "-f", "webvtt", str(j.dir / "s1.vtt"),
            "-map", "0:s:2", "-c:s", "webvtt", "-flush_packets", "1", "-f", "webvtt", str(j.dir / "s2.vtt"),
        ])
        self.assertLess(cmd.index("-vf"), hls)  # video filter stays on the HLS output
        self.assertLess(cmd.index("-sn"), hls)

    def test_no_tracks_and_cap(self):
        j = self._job("remux", {})
        cmd = j._cmd("copy")
        self.assertEqual(cmd[-1], str(j.dir / "out.m3u8"))
        self.assertIn("0:a:0?", cmd)
        many = {"tracks": {"subs": [{"i": n, "text": True} for n in range(12)]}}
        cmd = self._job("remux", many)._cmd("copy")
        self.assertEqual(sum(1 for x in cmd if x.endswith(".vtt")), 8)


VTT = "WEBVTT\n\n00:02.000 --> 00:04.000\nHello\n\n00:15.000 --> 00:17.000\nFifteen é\n\n00:25.000 --> 00:2"


class Subs(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "7-remux-1"
        self.dir.mkdir()
        self.job = SimpleNamespace(dir=self.dir, finished=False)
        self.vod = SimpleNamespace(jobs={7: self.job}, _sk=lambda mid, v="": mid)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def subs(self, *a):
        return await Vod.subs(self.vod, *a)

    async def test_no_job(self):
        self.assertEqual(await Vod.subs(SimpleNamespace(jobs={}, _sk=lambda mid, v="": mid), 7, 0, 5, "x"),
                         {"job": "", "text": "", "next": 0, "done": False})

    async def test_no_file_yet(self):
        self.assertEqual(await self.subs(7, 0, 0, "7-remux-1"),
                         {"job": "7-remux-1", "text": "", "next": 0, "done": False})

    async def test_complete_blocks_then_rest(self):
        (self.dir / "s0.vtt").write_bytes(VTT.encode())
        r = await self.subs(7, 0, 0, "")
        self.assertEqual(r["job"], "7-remux-1")
        self.assertTrue(r["text"].endswith("Fifteen é\n\n"))
        self.assertNotIn("00:25", r["text"])
        self.assertEqual(r["next"], len(r["text"].encode()))
        nxt = r["next"]
        r = await self.subs(7, 0, nxt, "7-remux-1")  # nothing complete yet
        self.assertEqual((r["text"], r["next"]), ("", nxt))
        with open(self.dir / "s0.vtt", "ab") as f:
            f.write(b"7.000\nLast\n\n00:28.000 --> 00:29")
        r = await self.subs(7, 0, nxt, "7-remux-1")
        self.assertEqual(r["text"], "00:25.000 --> 00:27.000\nLast\n\n")
        nxt = r["next"]
        self.job.finished = True
        r = await self.subs(7, 0, nxt, "7-remux-1")
        self.assertEqual(r, {"job": "7-remux-1", "text": "00:28.000 --> 00:29", "next": nxt + 19, "done": True})

    async def test_other_job_reads_from_zero(self):
        (self.dir / "s0.vtt").write_bytes(VTT.encode())
        r = await self.subs(7, 0, 30, "old-job")
        self.assertTrue(r["text"].startswith("WEBVTT"))


class Routes(unittest.TestCase):
    def setUp(self):
        calls = self.calls = []

        class FakeVod:
            jobs = {}

            async def info(self, mid, v=""):
                return {"auto": "direct", "duration": 12, "tracks": {"audio": [{"i": 0}, {"i": 1}], "subs": []}}

            def touch(self, mid, v=""):
                pass

            def _sk(self, mid, v=""):
                return mid

            async def hls_start(self, mid, mode, info, k, audio=0, v="", ac="aac"):
                calls.append((mode, audio))
                assert ac == "aac"  # dev126: web players (no cap) keep AAC

            playlist = staticmethod(Vod.playlist)
            subs = Vod.subs

        class FakeLive:
            def tracks(self, uuid):
                return {"audio": 1, "tracks": [{"type": 15, "lang": ""}, {"type": 129, "lang": "eng"}]}

        class FakeChannels:
            async def find(self, cid):
                return {"uuid": "u", "name": "c"}

        app = Starlette(routes=[
            Route("/api/vod/movies/{mid:int}/play", main.vod_play),
            Route("/api/vod/movies/{mid:int}/subs/{n:int}", main.vod_subs),
            Route("/api/live/{cid:int}/tracks", main.live_tracks),
        ])
        app.state.vod = FakeVod()
        app.state.live = FakeLive()
        app.state.channels = FakeChannels()
        app.state.stats = SimpleNamespace(note=lambda *a: None)
        self.c = TestClient(app)

    def test_play_audio_forces_remux(self):
        r = self.c.get("/api/vod/movies/7/play?a=1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["x-zapp-mode"], "remux")
        self.assertIn("hls/remux/0.ts?a=1", r.text)
        self.assertEqual(self.calls, [("remux", 1)])

    def test_play_audio_out_of_range_and_bad(self):
        r = self.c.get("/api/vod/movies/7/play?a=5&mode=transcode")
        self.assertEqual(r.headers["x-zapp-mode"], "transcode")
        self.assertNotIn("?a=", r.text)
        self.assertEqual(self.calls, [("transcode", 0)])
        for bad in ("x", "-1", "32"):
            self.assertEqual(self.c.get(f"/api/vod/movies/7/play?a={bad}").status_code, 400)

    def test_subs_and_tracks(self):
        r = self.c.get("/api/vod/movies/7/subs/0?o=12&j=z")
        self.assertEqual(r.json(), {"job": "", "text": "", "next": 0, "done": False})
        self.assertEqual(r.headers["cache-control"], "no-store")
        r = self.c.get("/api/live/3/tracks")
        self.assertEqual(r.json()["audio"], 1)
        self.assertEqual(r.headers["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main()
