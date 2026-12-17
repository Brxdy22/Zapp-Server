"""dev118: cap= parsing, pick_native matrix (real TV device facts), probe extras, no-cap parity on /info + /play."""
import asyncio
import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from starlette.requests import Request

from zapp import db, main, native as zn
from zapp import vod as zvod

# caps read on real TV devices (contract grammar; the app's probe gives the runtime truth)
ONN = ("v:h264,hevc,hevc10,av1,av110,vp9,vp910,mpeg2,dv5,dv8,dv10;a:aac,ac3,eac3,eac3joc,ac4,dts,dtshd,opus,flac,"
       "mp3;p:ac3,eac3,eac3joc;h:hdr10,hlg,hdr10p;c:mkv,mp4,ts,webm")  # soundbar: no DTS; sink: no DV
SONY = ("v:h264,hevc,hevc10,vp9,vp910,mpeg2,dv4,dv5,dv8;a:aac,ac3,eac3,eac3joc,ac4,dts,dtshd,opus,flac,mp3;"
        "p:ac3,eac3,eac3joc,ac4,dts,dtshd;h:dv,hdr10,hlg;c:mkv,mp4,ts,webm")  # sw AV1 only -> no av1 token
FIRE = "v:h264,hevc,hevc10,vp9,vp910,mpeg2,dv5;a:aac,ac3,eac3,opus;p:;h:hdr10;c:mkv,mp4,ts,webm"  # no DTS, no AV1

MKV = "matroska,webm"
MP4 = "mov,mp4,m4a,3gp,3g2,mj2"


def info(codec="hevc", pix="yuv420p10le", w=3840, h=2160, tr="smpte2084", dv=None, compat=None, dovi=None,
         acodec="eac3", aprof=None, fmt=MKV, fps=23.976, br=20_000_000, audio=True):
    v = {"codec": codec, "pix_fmt": pix, "width": w, "height": h, "transfer": tr, "primaries": "bt2020"}
    if dv is not None or dovi:
        v["dovi"] = True
    if dv is not None:
        v["dv_profile"] = dv
    if compat is not None:
        v["dv_compat"] = compat
    if fps:
        v["fps"] = fps
    return {"format": fmt, "bitrate": br, "video": v,
            "audio": {"codec": acodec, "profile": aprof, "channels": 6} if audio else None}


def pick(i, cap):
    return zn.pick_native(i, zn.parse_cap(cap))


class Matrix(unittest.TestCase):
    def check(self, i, cap, mode, reason, ok=True, **kw):
        n = pick(i, cap)
        self.assertEqual((n["mode"], n["reason"], n["ok"]), (mode, reason, ok), n)
        for k, x in kw.items():
            self.assertEqual(n[k], x, (k, n))
        return n

    def test_dv5(self):
        i = info(dv=5, compat=0, tr=None)
        # dev124: the server transcode cannot reshape DV (green / purple) -> a DV5 decoder plays it direct;
        # without a DV display the box's DV engine maps it (hdr_out tonemap)
        self.check(i, ONN, "direct", "ok", hdr="dv", hdr_out="tonemap", hdr_src="dv5")
        self.check(i, SONY, "direct", "ok", hdr="dv", audio="pass", hdr_out="dv")
        self.check(i, FIRE, "direct", "ok", hdr="dv", hdr_out="tonemap")  # fixture h:hdr10 (no dv)
        self.check(info(dv=5, tr=None), ONN, "direct", "ok", hdr="dv")  # no compat id: profile 5 = none
        self.check(info(dv=5, tr=None), "v:h264,hevc10;a:aac;h:hdr10;c:mkv", "transcode", "dv5",
                   hdr_warn="dvcolors", hdr_out="sdr")
        self.check(info(dv=5, tr=None, acodec="truehd"), SONY, "transcode", "audio_truehd")  # remux would drop DV

    def test_dv8(self):
        i = info(dv=8, compat=1)
        self.check(i, ONN, "direct", "ok", hdr="dvbase", audio="pass")
        self.check(i, SONY, "direct", "ok", hdr="dv")
        self.check(i, FIRE, "direct", "ok", hdr="dvbase", audio="decode")
        self.check(info(dv=8, compat=1, acodec="truehd"), SONY, "remux", "audio_truehd", hdr="dvbase", audio="pass",
                   ac="eac3")  # dev126: TrueHD -> server E-AC-3 5.1, passed through
        self.check(info(dv=8, compat=4, tr="arib-std-b67"), ONN, "direct", "ok", hdr="dvbase")
        self.check(info(dv=7), ONN, "remux", "dv7", hdr="dvbase", hdr_out="hdr10", audio="pass", ac="copy")  # dev124: no Media3 p7 fallback
        self.check(info(dv=10, compat=0, codec="av1"), ONN, "direct", "ok", hdr="dv", hdr_out="tonemap")  # dev124: dv10 decoder
        self.check(info(dv=10, compat=0, codec="av1"), "v:h264,av110;a:aac;h:hdr10;c:mkv", "transcode", "dv_nofallback")
        self.check(info(dv=10, compat=1, codec="av1"), ONN, "direct", "ok", hdr="dvbase")

    def test_dv_unknown_profile(self):
        self.check(info(dovi=True), SONY, "transcode", "dv_unknown")  # old cached probe: no profile

    def test_hdr10_4k_fire(self):
        n = self.check(info(), FIRE, "direct", "ok", hdr="hdr10", audio="decode", heavy=True, fps=23.976)
        self.assertEqual(set(n), {"ok", "mode", "reason", "audio", "hdr", "fps", "heavy", "hdr_src", "hdr_out", "hdr_warn", "ac"})
        self.check(info(h=1080, w=1920, br=8_000_000, tr="bt709", pix="yuv420p"), FIRE, "direct", "ok",
                   hdr="sdr", heavy=False)
        self.check(info(h=1080, w=1920, br=30_000_000), FIRE, "direct", "ok", heavy=True)  # high bitrate

    def test_av1(self):
        self.check(info(codec="av1", pix="yuv420p", tr=None, acodec="opus", fmt=MKV), ONN, "direct", "ok")
        self.check(info(codec="av1"), ONN, "direct", "ok")  # 10-bit -> av110
        self.check(info(codec="av1"), SONY, "transcode", "video_av110", hdr="sdr")
        self.check(info(codec="av1", pix="yuv420p"), FIRE, "transcode", "video_av1")
        self.check(info(codec="av1", pix="yuv420p", acodec="dts"), ONN, "transcode", "audio_dts")  # no AV1 in TS

    def test_dts(self):
        i = info(acodec="dts", aprof="DTS")
        self.check(i, ONN, "remux", "audio_dts", audio="pass", ac="eac3", hdr="hdr10", heavy=True)  # decoder alone: not used
        self.check(i, SONY, "direct", "ok", audio="pass")
        self.check(i, FIRE, "remux", "audio_dts", audio="decode", ac="eac3")  # E-AC-3 decoder, no passthrough
        ma = info(acodec="dts", aprof="DTS-HD MA")
        self.check(ma, SONY, "direct", "ok", audio="pass")
        self.check(ma, ONN, "remux", "audio_dtshd")
        self.check(info(acodec="dts", aprof="DTS-HD MA + DTS:X"), SONY, "direct", "ok")
        self.check(info(acodec="truehd"), SONY, "remux", "audio_truehd")

    def test_eac3(self):
        self.check(info(acodec="eac3"), ONN, "direct", "ok", audio="pass")
        self.check(info(acodec="eac3", aprof="Dolby Digital Plus + Dolby Atmos"), ONN, "direct", "ok", audio="pass")
        self.check(info(acodec="eac3", aprof="Dolby Digital Plus + Dolby Atmos"), FIRE, "direct", "ok",
                   audio="decode")  # eac3 decoder plays the JOC core
        self.check(info(acodec="ac3"), FIRE, "direct", "ok", audio="decode")
        self.check(info(acodec="aac"), ONN, "direct", "ok", audio="decode")

    def test_video_and_container(self):
        self.check(info(codec="h264", pix="yuv420p10le", tr=None), ONN, "transcode", "video_h264")  # Hi10P
        self.check(info(codec="mpeg4", pix="yuv420p", tr=None, fmt="avi"), ONN, "transcode", "video_mpeg4")
        self.check(info(codec="h264", pix="yuv420p", tr=None, acodec="mp3", fmt="avi"), ONN, "remux", "container")
        self.check(info(codec="vp9", pix="yuv420p", tr=None, acodec="opus", fmt=MKV), FIRE, "direct", "ok")
        self.check(info(codec="vp9", pix="yuv420p", tr=None, acodec="flac", fmt=MKV), FIRE, "transcode", "audio_flac")
        self.check(info(codec="h264", pix="yuv420p", tr=None, acodec="aac", fmt=MP4), FIRE, "direct", "ok")
        self.check(info(codec="hevc", pix="yuv420p", tr=None, fmt="mpegts"), ONN, "direct", "ok")
        self.check(info(codec="mpeg2video", pix="yuv420p", tr=None, acodec="mp2", fmt="mpegts"), ONN, "remux",
                   "audio_mp2")

    def test_no_audio_and_missing_hls_codecs(self):
        self.check(info(audio=False), ONN, "direct", "ok", audio="none")
        self.check(info(codec="mpeg4", audio=False), "v:hevc;a:aac", "transcode", "video_mpeg4,no_h264", ok=False)
        self.check(info(codec="mpeg4"), "v:h264;a:", "transcode", "video_mpeg4,no_aac", ok=False)
        self.check(info(acodec="dts"), "v:hevc10;a:;c:mkv", "remux", "audio_dts,no_aac", ok=False)
        self.check(info(), "v:;a:;p:;h:;c:", "transcode", "video_hevc10,no_h264,no_aac", ok=False)

    def test_odd_info(self):
        for bad in (None, {}, {"video": None}, {"video": {"height": "x", "fps": "nan"}}, "x", []):
            n = zn.pick_native(bad, zn.parse_cap(ONN))
            self.assertEqual(n["mode"], "transcode")
            self.assertIsNone(n["fps"])


class Parse(unittest.TestCase):
    def test_contract(self):
        c = zn.parse_cap(ONN)
        self.assertIn("av1", c["v"])
        self.assertEqual(c["p"], {"ac3", "eac3", "eac3joc"})
        self.assertEqual(zn.parse_cap("v:h264"), {"v": {"h264"}, "a": set(), "p": set(), "h": set(), "c": set()})
        self.assertEqual(zn.parse_cap("V:H264,HEVC;A:AAC")["v"], {"h264", "hevc"})  # lowercased
        self.assertEqual(zn.parse_cap("v:h264,zz9;q:x,y;a:aac,,;")["v"], {"h264"})  # unknowns, empties ignored
        self.assertEqual(zn.parse_cap("v:h264;v:hevc")["v"], {"h264", "hevc"})
        self.assertEqual(zn.parse_cap("p:;h:;c:")["c"], set())
        self.assertEqual(zn.parse_cap("p:aac")["p"], set())  # aac is no passthrough token

    def test_bad_is_none(self):
        for s in (None, "", 5, b"v:h264", ["v:h264"], "v", "v:h264;a", ":h264", "v:h264 ", "v:h-264",
                  "v:h264;a:é", "v:" + "h264," * 200, "x" * 513, "v:h264\n", "v=h264", "v:h264&a:aac"):
            self.assertIsNone(zn.parse_cap(s), s)
        self.assertIsNotNone(zn.parse_cap("v:" + "a" * 510))  # 512 chars: allowed, token unknown
        self.assertIsNone(zn.parse_cap("v:" + "a" * 511))

    def test_fuzz(self):
        rnd = random.Random(118)
        alpha = "abcdefghijklmnopqrstuvwxyz0123456789:;,VAPHC -_=&%\x00é"
        toks = sorted(set().union(*zn.KNOWN.values()))
        for _ in range(3000):
            if rnd.random() < 0.5:
                s = "".join(rnd.choice(alpha) for _ in range(rnd.randint(0, 80)))
            else:
                s = ";".join(rnd.choice("vaphcxz") + ":" + ",".join(rnd.choice(toks) for _ in range(rnd.randint(0, 5)))
                             for _ in range(rnd.randint(0, 7)))
            c = zn.parse_cap(s)
            if c is None:
                continue
            self.assertEqual(set(c), set(zn.KNOWN))
            for k, v in c.items():
                self.assertLessEqual(v, zn.KNOWN[k])
            n = zn.pick_native(info(), c)  # never raises on any parsed cap
            self.assertIn(n["mode"], ("direct", "remux", "transcode"))
            self.assertTrue(zn.header(n).isascii())


class Probe(unittest.TestCase):
    def test_extra(self):
        self.assertEqual(zn.probe_extra({"avg_frame_rate": "24000/1001"}), {"fps": 23.976})
        self.assertEqual(zn.probe_extra({"avg_frame_rate": "0/0", "r_frame_rate": "25/1"}), {"fps": 25.0})
        self.assertEqual(zn.probe_extra({"avg_frame_rate": "x/y"}), {})
        self.assertEqual(zn.probe_extra({}), {})
        self.assertEqual(zn.probe_extra(None), {})
        s = {"avg_frame_rate": "60/1", "side_data_list": [
            {"side_data_type": "DOVI configuration record", "dv_profile": 8, "dv_bl_signal_compatibility_id": 1}]}
        self.assertEqual(zn.probe_extra(s), {"fps": 60.0, "dv_profile": 8, "dv_compat": 1})
        self.assertEqual(zn.probe_extra({"side_data_list": [{"dv_profile": "8"}, "x"]}), {})

    def test_probe_cmd_and_info(self):
        class Proc:
            returncode = 0

            def __init__(self, out):
                self.out = out

            async def communicate(self):
                return self.out, b""

        out = json.dumps({"format": {"format_name": MKV, "duration": "100"}, "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "hevc", "pix_fmt": "yuv420p10le", "width": 3840,
             "height": 2160, "avg_frame_rate": "24000/1001", "color_transfer": "smpte2084",
             "side_data_list": [{"side_data_type": "DOVI configuration record", "dv_profile": 5,
                                 "dv_bl_signal_compatibility_id": 0}]}]}).encode()
        args = []

        async def go():
            tmp = tempfile.TemporaryDirectory()
            conn = db.connect(Path(tmp.name))
            v = zvod.Vod(None, conn, Path(tmp.name) / "vod", 0)

            async def exec_(*a, **kw):
                args.append(a)
                return Proc(out)

            class Src:
                async def _drop_cur(self):
                    pass

            async def source(mid, v=""):
                return Src()

            async def meta(mid):
                return {"name": "X"}, {"account": 1}

            v.source, v._meta = source, meta
            try:
                with mock.patch.object(zvod.asyncio, "create_subprocess_exec", exec_):
                    return await v._probe(5)
            finally:
                v.reaper.cancel()
                conn.close()
                tmp.cleanup()

        i = asyncio.run(go())
        ent = args[0][args[0].index("-show_entries") + 1]
        self.assertIn("avg_frame_rate", ent)
        self.assertIn("dv_profile", ent)
        self.assertEqual((i["video"]["fps"], i["video"]["dv_profile"], i["video"]["dv_compat"]), (23.976, 5, 0))
        self.assertEqual(i["auto"], "transcode")  # browser pick unchanged by the new fields
        self.assertEqual(pick(i, "v:h264,hevc10;a:aac;h:hdr10;c:mkv")["reason"], "dv5")  # dev124: no dv5 decoder


INFO = {"id": 5, "auto": "remux", "format": MKV, "tracks": {"audio": [], "subs": []}, **info()}


class Routes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        async def vinfo(mid, refresh=False, v=""):
            return dict(INFO)

        async def proxy(mid, rng, viewer, v):
            async def body():
                yield b"x"
            return 200, {"Content-Type": "video/x-matroska"}, body()

        async def hls_start(*a):
            self.started.append(a)

        self.started = []
        vod = SimpleNamespace(info=vinfo, proxy=proxy, hls_start=hls_start, touch=lambda *a: None,
                              playlist=lambda info, mode, a, v, ac="aac": b"#EXTM3U\n")
        self.st = SimpleNamespace(vod=vod, playback=SimpleNamespace(resume_of=lambda *a: None),
                                  stats=SimpleNamespace(note=lambda *a: None))

    def req(self, qs=b""):
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        return Request({"type": "http", "method": "GET", "path": "/api/vod/movies/5/info", "query_string": qs,
                        "headers": [], "path_params": {"mid": 5}, "app": SimpleNamespace(state=self.st),
                        "state": {"profile": 1}}, receive)

    async def test_info_no_cap_parity(self):
        # the dev117 answer; 1.1.2.1: plus hdr_tx for this HDR (auto remux) title, the web note for a transcode
        old = main.JSONResponse({**INFO, "hdr_tx": {"hdr_src": "hdr10", "hdr_out": "sdr", "hdr_warn": "washed"}},
                                headers={"Cache-Control": "no-cache"})
        for qs in (b"", b"cap=", b"cap=v%3Dh264", b"cap=" + b"v:h264," * 100, b"x=1"):
            r = await main.vod_info(self.req(qs))
            self.assertEqual(r.body, old.body, qs)
            self.assertEqual(r.headers.items(), old.headers.items())
            self.assertNotIn("native", json.loads(r.body))

    async def test_info_with_cap(self):
        r = await main.vod_info(self.req(b"cap=" + ONN.encode()))
        d = json.loads(r.body)
        self.assertEqual(d["native"], {"ok": True, "mode": "direct", "reason": "ok", "audio": "pass", "hdr": "hdr10",
                                       "fps": 23.976, "heavy": True, "hdr_src": "hdr10", "hdr_out": "hdr10", "hdr_warn": "",
                                       "ac": "copy"})
        self.assertEqual({k: v for k, v in d.items() if k != "native"}, INFO)  # rest of the answer unchanged

    async def test_play_no_cap_parity_and_header(self):
        for mode, qs in (("direct", b"mode=direct"), ("remux", b"")):
            r = await main.vod_play(self.req(qs))
            self.assertNotIn("x-zapp-native", r.headers)
            r = await main.vod_play(self.req(qs + b"&cap=" + FIRE.encode()))
            self.assertEqual(r.headers["x-zapp-native"], "direct;ok;1")
            if mode == "remux":  # no cap: auto = the browser pick; dev119: with an ok cap auto = native plan
                self.assertNotIn("x-zapp-mode", r.headers)  # direct (byte proxy), see test_native119
                self.assertEqual([a[1] for a in self.started], ["remux"])
        r = await main.vod_play(self.req(b"mode=direct&cap=v:h264"))
        self.assertEqual(r.headers["x-zapp-native"], "transcode;video_hevc10,no_aac;0")


if __name__ == "__main__":
    unittest.main()
