"""dev126 (F9 S5): native HLS job audio (copy / E-AC-3 / AAC) from the device cap; web players unchanged."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.requests import Request

from zapp import main, native as zn
from zapp import vod as zvod
from test_native118 import FIRE, INFO, ONN, SONY, info


def cap(s):
    return zn.parse_cap(s)


class HlsAudio(unittest.TestCase):
    def test_rules(self):
        h = zn.hls_audio
        self.assertEqual(h({"codec": "eac3", "channels": 6}, cap(ONN)), "copy")  # passthrough kept
        self.assertEqual(h({"codec": "ac3", "channels": 6}, cap(FIRE)), "copy")  # device decode
        self.assertEqual(h({"codec": "aac", "channels": 2}, cap(FIRE)), "copy")
        self.assertEqual(h({"codec": "dts", "profile": "DTS-HD MA", "channels": 8}, cap(ONN)), "eac3")
        self.assertEqual(h({"codec": "truehd", "channels": 8}, cap(FIRE)), "eac3")  # decode E-AC-3
        self.assertEqual(h({"codec": "dts", "channels": 2}, cap(FIRE)), "aac")  # stereo: AAC is enough
        self.assertEqual(h({"codec": "flac", "channels": 6}, cap(SONY)), "eac3")  # not a TS copy codec
        self.assertEqual(h({"codec": "truehd", "channels": 8}, cap("v:hevc;a:aac;c:mkv")), "aac")  # no E-AC-3
        self.assertEqual(h({"codec": "eac3", "channels": 6}, cap("v:hevc;a:aac;c:mkv")), "aac")  # cannot play it
        self.assertEqual(h(None, cap(ONN)), "aac")
        self.assertEqual(h({}, cap(ONN)), "aac")
        self.assertEqual(h({"codec": "eac3", "channels": 6}, cap(ONN), "aac"), "aac")  # VOD_NATIVE_AUDIO=aac

    def test_plan_fields(self):
        n = zn.pick_native(info(acodec="truehd"), cap(ONN))
        self.assertEqual((n["mode"], n["ac"], n["audio"], n["ok"]), ("remux", "eac3", "pass", True))
        n = zn.pick_native(info(acodec="truehd"), cap("v:hevc10;a:eac3;c:mkv"))  # no AAC decoder: fine with E-AC-3
        self.assertEqual((n["mode"], n["ac"], n["audio"], n["ok"]), ("remux", "eac3", "decode", True))
        n = zn.pick_native(info(acodec="dts", aprof="DTS"), cap("v:hevc10;a:aac;c:mkv"))
        self.assertEqual((n["ac"], n["audio"]), ("aac", "aac"))
        n = zn.pick_native(info(fmt="avi"), cap(ONN))  # container remux: source E-AC-3 copied
        self.assertEqual((n["mode"], n["reason"], n["ac"], n["audio"]), ("remux", "container", "copy", "pass"))
        n = zn.pick_native(info(audio=False, fmt="avi"), cap(ONN))
        self.assertEqual((n["ac"], n["audio"]), ("aac", "none"))


class Job(unittest.TestCase):
    def job(self, ac, ch=8, a=0):
        tr = {"audio": [{"i": 0, "channels": ch}, {"i": 1, "channels": 2}], "subs": []}
        v = SimpleNamespace(port=1, key="k", tmp=Path("/nonexistent"))
        return zvod.HlsJob(v, SimpleNamespace(mid=5), "remux", {"tracks": tr, "video": {}}, 0, a, None, ac)

    def args(self, j):
        c = j._cmd("copy")
        return c[c.index("-c:a"):c.index("-copyts")]

    def test_ffmpeg_audio(self):
        self.assertEqual(self.args(self.job("aac")), ["-c:a", "aac", "-b:a", "192k", "-ac", "2"])  # as before
        self.assertEqual(self.args(self.job("copy")), ["-c:a", "copy"])
        self.assertEqual(self.args(self.job("eac3")), ["-c:a", "eac3", "-b:a", "640k", "-ac", "6"])  # 7.1 folded
        self.assertEqual(self.args(self.job("eac3", ch=6)), ["-c:a", "eac3", "-b:a", "640k"])
        self.assertEqual(self.args(self.job("eac3", a=1)), ["-c:a", "eac3", "-b:a", "640k"])  # picked track's channels

    def test_playlist(self):
        pl = zvod.Vod.playlist({"duration": 10}, "remux", 0, "", "aac").decode()
        self.assertEqual(pl, zvod.Vod.playlist({"duration": 10}, "remux").decode())  # web: byte for byte
        self.assertNotIn("ac=", pl)
        self.assertIn("hls/remux/0.ts?a=1&v=x&ac=eac3", zvod.Vod.playlist({"duration": 10}, "remux", 1, "x", "eac3").decode())


class Play(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.info = dict(INFO)

        async def vinfo(mid, refresh=False, v=""):
            return dict(self.info)

        async def hls_start(*a):
            self.started.append(a)

        async def segment(*a):
            self.seg.append(a)
            return None

        self.started, self.seg = [], []
        vod = SimpleNamespace(info=vinfo, hls_start=hls_start, touch=lambda *a: None, segment=segment, jobs={}, sources={},
                              _sk=lambda mid, v="": (mid, v) if v else mid,
                              peers=[], playlist=lambda info, mode, a, v, ac="aac": f"#{mode} {ac}".encode())
        self.st = SimpleNamespace(vod=vod, playback=SimpleNamespace(resume_of=lambda *a: None),
                                  stats=SimpleNamespace(note=lambda *a: None))

    def req(self, qs=b"", path="/api/vod/movies/5/play", pp=None):
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        return Request({"type": "http", "method": "GET", "path": path, "query_string": qs, "headers": [],
                        "path_params": pp or {"mid": 5}, "app": SimpleNamespace(state=self.st),
                        "state": {"profile": 1}}, receive)

    async def test_play(self):
        self.info = {**INFO, **info(acodec="truehd"), "auto": "remux",
                     "tracks": {"audio": [{"i": 0, "codec": "truehd", "channels": 8},
                                          {"i": 1, "codec": "ac3", "channels": 6}], "subs": []}}
        r = await main.vod_play(self.req(b"cap=" + ONN.encode()))
        self.assertEqual((r.body, self.started[-1][-1]), (b"#remux eac3", "eac3"))
        r = await main.vod_play(self.req(b"a=1&cap=" + ONN.encode()))  # picked AC-3 track: copied
        self.assertEqual((r.body, self.started[-1][-1]), (b"#remux copy", "copy"))
        r = await main.vod_play(self.req(b"mode=remux"))  # web: AAC, as before
        self.assertEqual((r.body, self.started[-1][-1]), (b"#remux aac", "aac"))
        self.info["tracks"]["subs"] = []
        r = await main.vod_play(self.req(b"mode=remux&cap=v:h264"))  # plan not ok: the web pick, AAC
        self.assertEqual(self.started[-1][-1], "aac")

    async def test_segment_ac(self):
        pp = {"mid": 5, "mode": "remux", "seq": 3}
        for qs, ac in ((b"", "aac"), (b"ac=copy", "copy"), (b"ac=eac3&a=1", "eac3")):
            with self.assertRaises(main.HTTPException):  # fake segment: none
                await main.vod_segment(self.req(qs, "/api/vod/movies/5/hls/remux/3.ts", pp))
            self.assertEqual(self.seg[-1][-1], ac)
        n = len(self.seg)
        with self.assertRaises(main.HTTPException) as e:
            await main.vod_segment(self.req(b"ac=dts", "/api/vod/movies/5/hls/remux/3.ts", pp))
        self.assertEqual((e.exception.status_code, len(self.seg)), (400, n))


if __name__ == "__main__":
    unittest.main()
