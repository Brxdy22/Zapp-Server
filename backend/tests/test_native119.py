"""dev119 (F9 S3a): /play?cap= serves the native plan's mode for auto; no / bad cap = the old answer byte for byte."""
import unittest
from types import SimpleNamespace

from starlette.requests import Request

from zapp import main, native as zn
from test_native118 import FIRE, INFO, ONN, SONY, info

BAD = (b"", b"cap=", b"cap=v%3Dh264", b"cap=" + b"v:h264," * 100, b"cap=V:H264;%20", b"x=1")


class Play(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.info = dict(INFO)

        async def vinfo(mid, refresh=False, v=""):
            return dict(self.info)

        async def proxy(mid, rng, viewer, v):
            async def body():
                yield b"x"
            return 206 if rng else 200, {"Content-Type": "video/x-matroska", "Content-Range": rng or ""}, body()

        async def hls_start(*a):
            self.started.append(a)

        self.started = []
        vod = SimpleNamespace(info=vinfo, proxy=proxy, hls_start=hls_start, touch=lambda *a: None,
                              playlist=lambda info, mode, a, v, ac="aac": f"#EXTM3U\n#{mode} a={a}\n".encode())
        self.st = SimpleNamespace(vod=vod, playback=SimpleNamespace(resume_of=lambda *a: None),
                                  stats=SimpleNamespace(note=lambda *a: None))

    def req(self, qs=b"", headers=()):
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        return Request({"type": "http", "method": "GET", "path": "/api/vod/movies/5/play", "query_string": qs,
                        "headers": list(headers), "path_params": {"mid": 5}, "app": SimpleNamespace(state=self.st),
                        "state": {"profile": 1}}, receive)

    async def answer(self, qs, headers=()):
        self.started = []
        r = await main.vod_play(self.req(qs, headers))
        body = r.body if hasattr(r, "body") else None
        return r.status_code, sorted(r.headers.items()), body, [x[1:] for x in self.started]

    async def test_no_cap_identical(self):
        """Every mode, track and range: a missing or invalid cap gives exactly the dev118 no-cap answer."""
        self.info = {**INFO, "tracks": {"audio": [{"i": 0}, {"i": 1}], "subs": []}}
        for auto in ("direct", "remux", "transcode"):
            self.info["auto"] = auto
            for base in (b"", b"mode=auto", b"mode=direct", b"mode=remux", b"mode=transcode", b"mode=auto&a=1",
                         b"mode=direct&a=1", b"mode=auto&t=600"):
                for hd in ((), ((b"range", b"bytes=0-"),)):
                    ref = await self.answer(base, hd)
                    for bad in BAD:
                        qs = base + (b"&" if base and bad else b"") + bad
                        got = await self.answer(qs, hd)
                        self.assertEqual(got, ref, (auto, qs, hd))
                        self.assertNotIn("x-zapp-native", dict(got[1]))

    async def test_auto_is_the_native_plan(self):
        # 4K HEVC10 HDR10 MKV + E-AC-3: direct on all three TVs
        for cap in (ONN, SONY, FIRE):
            st, h, body, started = await self.answer(b"mode=auto&cap=" + cap.encode())
            self.assertEqual(dict(h)["x-zapp-native"], "direct;ok;1")
            self.assertEqual(started, [])  # byte proxy, no HLS job
            self.assertEqual(dict(h)["content-type"], "video/x-matroska")

    async def test_remux_and_transcode_plans(self):
        cases = (
            (info(acodec="dts", aprof="DTS"), FIRE, "remux"),  # no DTS decode / passthrough: server AAC
            (info(fmt="avi"), ONN, "remux"),  # container
            (info(codec="vp8", pix="yuv420p"), ONN, "transcode"),
        )
        for i, cap, mode in cases:
            self.info = {**INFO, **i, "auto": "direct"}
            n = zn.answer(self.info, cap)
            self.assertEqual((n["mode"], n["ok"]), (mode, True), n)
            st, h, body, started = await self.answer(b"cap=" + cap.encode())
            self.assertEqual(dict(h)["x-zapp-mode"], mode)
            self.assertEqual(dict(h)["x-zapp-native"], zn.header(n))
            self.assertEqual([s[0] for s in started], [mode])
            self.assertIn(f"#{mode} ".encode(), body)

    async def test_not_ok_keeps_browser_auto(self):
        self.info = {**INFO, "auto": "remux"}
        st, h, body, started = await self.answer(b"cap=v:h264")  # no hevc10, no aac: plan not ok
        self.assertEqual(dict(h)["x-zapp-native"], "transcode;video_hevc10,no_aac;0")
        self.assertEqual(dict(h)["x-zapp-mode"], "remux")
        self.assertEqual([s[0] for s in started], ["remux"])

    async def test_explicit_mode_and_audio_pick(self):
        self.info = {**INFO, "tracks": {"audio": [{"i": 0}, {"i": 1}], "subs": []}}
        st, h, body, started = await self.answer(b"mode=transcode&cap=" + ONN.encode())
        self.assertEqual([s[0] for s in started], ["transcode"])  # a picked mode wins over the plan
        st, h, body, started = await self.answer(b"mode=auto&a=1&cap=" + ONN.encode())
        self.assertEqual([s[0] for s in started], ["remux"])  # direct cannot pick audio: remux, as on the web
        self.assertEqual(started[0][3], 1)


if __name__ == "__main__":
    unittest.main()
