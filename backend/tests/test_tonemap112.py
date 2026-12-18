"""1.1.2: HDR -> SDR tone-map on the server transcode (tonemap_opencl on the GPU), BT.709 output tags on every
transcode, OpenCL probe once, VOD_TONEMAP gpu | auto | off, DV5 / DV10.0 not tone-mapped (dvcolors note, web too)."""
import asyncio
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from starlette.requests import Request

from zapp import main, native as zn
from zapp import vod as zvod

MKV = "matroska,webm"
ONN = ("v:h264,hevc,hevc10,av1,av110,vp9,vp910,mpeg2,dv5,dv8,dv10;a:aac,ac3,eac3,eac3joc,ac4,dts,dtshd,opus,flac,"
       "mp3;p:ac3,eac3,eac3joc;h:hdr10,hlg,hdr10p;c:mkv,mp4,ts,webm")
NO_HEVC = "v:h264;a:aac;p:;h:hdr10;c:mkv,mp4,ts"  # a native player that must get the transcode


def vid(tr="smpte2084", h=2160, prim="bt2020", dv=None, compat=None, dovi=None, codec="hevc"):
    v = {"codec": codec, "pix_fmt": "yuv420p10le", "width": h * 16 // 9, "height": h, "transfer": tr, "primaries": prim}
    if dv is not None or dovi:
        v["dovi"] = True
    if dv is not None:
        v["dv_profile"] = dv
    if compat is not None:
        v["dv_compat"] = compat
    return v


def info(**kw):
    i = {"format": MKV, "video": vid(**kw), "audio": {"codec": "eac3", "channels": 6}}
    i["auto"] = zvod.pick_mode(i)
    return i


def job(i, mode="transcode", tm=""):
    vod = SimpleNamespace(tmp=Path("/t"), port=1, key="k", persist=True)
    j = zvod.HlsJob(vod, SimpleNamespace(mid=7, name="x"), mode, i, 0)
    j.tm = tm
    return j


def vf_of(c):
    return c[c.index("-vf") + 1]


def tags_of(c):
    """BT.709 frame tags at the end of the transcode filter (setparams) + the same as output options: both or none."""
    vf = vf_of(c) if "-vf" in c else ""
    opts = {c[k]: c[k + 1] for k in range(c.index("-i"), len(c) - 1)
            if c[k] in ("-color_primaries", "-color_trc", "-colorspace", "-color_range")}
    sp = vf.endswith(SP)
    if not sp and not opts:
        return {}
    assert sp and opts == {"-color_primaries": "bt709", "-color_trc": "bt709", "-colorspace": "bt709",
                           "-color_range": "tv"}, (vf, opts)
    return BT709


BT709 = {"primaries": "bt709", "trc": "bt709", "space": "bt709", "range": "tv"}
SP = ",setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"


class Src(unittest.TestCase):
    def test_tonemap_src(self):
        self.assertEqual(zn.tonemap_src(vid()), "hdr10")
        self.assertEqual(zn.tonemap_src(vid(tr="arib-std-b67")), "hlg")
        self.assertEqual(zn.tonemap_src(vid(tr="bt709", prim="bt709")), "")
        self.assertEqual(zn.tonemap_src(vid(tr=None)), "")  # untagged: frames lack the tag tonemap_opencl needs
        self.assertEqual(zn.tonemap_src(vid(dv=8, compat=1)), "hdr10")  # DV 8.1 = HDR10 base
        self.assertEqual(zn.tonemap_src(vid(tr="arib-std-b67", dv=8, compat=4)), "hlg")  # 8.4
        self.assertEqual(zn.tonemap_src(vid(dv=7)), "hdr10")  # 7: base compat 6 (HDR10)
        self.assertEqual(zn.tonemap_src(vid(dv=4, compat=2, tr="bt709")), "")
        self.assertEqual(zn.tonemap_src(vid(dv=5)), "")  # no base: IPTPQc2 colours, no tone-map
        self.assertEqual(zn.tonemap_src(vid(dv=5, tr=None)), "")
        self.assertEqual(zn.tonemap_src(vid(dv=10, compat=0)), "")  # 10.0
        self.assertEqual(zn.tonemap_src(vid(dv=8, compat=2)), "")  # SDR base: nothing to tone-map
        self.assertEqual(zn.tonemap_src(vid(dovi=True)), "hdr10")  # old cached probe (profile unknown): by tag
        self.assertEqual(zn.tonemap_src(None), "")


class Cmd(unittest.TestCase):
    def test_hdr10_1080_tonemap_chain(self):
        c = job(info(h=1080), tm="hdr10")._cmd("h264_nvenc")
        i = c.index("-i")
        self.assertEqual(c[c.index("-init_hw_device") + 1], "opencl=ocl")
        self.assertLess(c.index("-init_hw_device"), i)
        self.assertEqual(c[c.index("-filter_hw_device") + 1], "ocl")
        self.assertEqual(vf_of(c), "format=p010,hwupload,tonemap_opencl=tonemap=hable:desat=0:t=bt709:m=bt709:"
                                   "p=bt709:r=tv:format=nv12,hwdownload,format=nv12" + SP)
        self.assertEqual(tags_of(c), BT709)
        self.assertIn("h264_nvenc", c)
        self.assertIn("cuda", c)  # GPU decode stays

    def test_hdr10_4k_scale_before_tonemap(self):
        for enc in ("h264_nvenc", "libx264"):
            vf = vf_of(job(info(), tm="hdr10")._cmd(enc))
            self.assertTrue(vf.startswith("scale=-2:1080,format=p010,hwupload,tonemap_opencl="), vf)
            self.assertLess(vf.index("scale="), vf.index("tonemap_opencl"))

    def test_hlg(self):
        c = job(info(tr="arib-std-b67"), tm="hlg")._cmd("libx264")
        self.assertIn("tonemap_opencl", vf_of(c))
        self.assertIn("-init_hw_device", c)
        self.assertEqual(tags_of(c), BT709)

    def test_sdr_no_tonemap_bt709(self):
        c = job(info(tr="bt709", prim="bt709", codec="mpeg4", h=1080))._cmd("libx264")
        self.assertEqual(vf_of(c), "format=yuv420p" + SP)
        self.assertNotIn("-init_hw_device", c)
        self.assertNotIn("tonemap_opencl", " ".join(c))
        self.assertEqual(tags_of(c), BT709)

    def test_sd_source_keeps_its_tags(self):
        c = job(info(tr="smpte170m", prim="smpte170m", codec="mpeg2video", h=576))._cmd("libx264")
        self.assertEqual(tags_of(c), {})  # BT.601 content: no BT.709 relabel
        self.assertEqual(vf_of(c), "format=yuv420p")

    def test_hdr_without_tonemap_still_bt709(self):
        # OpenCL missing / VOD_TONEMAP=off / DV5: plain chain (as before), but no more BT.2020 / PQ on 8-bit out
        for i in (info(), info(dv=5), info(dv=5, prim="smpte170m")):
            c = job(i)._cmd("h264_nvenc")
            self.assertEqual(vf_of(c), "scale=-2:1080,format=yuv420p" + SP)
            self.assertNotIn("-init_hw_device", c)
            self.assertEqual(tags_of(c), BT709)

    def test_remux_untouched(self):
        c = job(info(), mode="remux", tm="hdr10")._cmd("copy")
        self.assertNotIn("-vf", c)
        self.assertNotIn("-init_hw_device", c)
        self.assertEqual(tags_of(c), {})


class Probe(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        zvod._TM.update(ok=None, task=None)
        zvod._PL.update(ok=None, task=None)  # 1.2.1: DV5 libplacebo probe
        self.calls = []

    def tearDown(self):
        zvod._TM.update(ok=None, task=None)
        zvod._PL.update(ok=None, task=None)

    def proc(self, rc):
        calls = self.calls

        async def fake(*a, **kw):
            calls.append(a)
            await asyncio.sleep(0.01)
            return SimpleNamespace(wait=lambda: _rc(rc))

        async def _rc(r):
            return r
        return fake

    def vod(self):
        v = zvod.Vod.__new__(zvod.Vod)
        v.tm_bad = set()
        return v

    async def test_probe_cached_once(self):
        v = self.vod()
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", self.proc(0)):
            r = await asyncio.gather(*(v.tonemap(info(), 7) for _ in range(5)))
            self.assertEqual(r, ["hdr10"] * 5)
            self.assertEqual(await v.tonemap(info(tr="arib-std-b67"), 8), "hlg")
            self.assertEqual(await self.vod().tonemap(info(), 9), "hdr10")  # shared by every pipeline
        self.assertEqual(len(self.calls), 1)
        a = self.calls[0]
        self.assertIn("opencl=ocl", a)
        self.assertIn("tonemap_opencl", " ".join(a))
        self.assertIs(zvod.tonemap_known(), True)

    async def test_probe_fails_plain_chain(self):
        v = self.vod()
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", self.proc(1)):
            self.assertEqual(await v.tonemap(info(), 7), "")
            self.assertEqual(await v.tonemap(info(), 7), "")
        self.assertEqual(len(self.calls), 1)
        self.assertIs(zvod.tonemap_known(), False)

    async def test_probe_missing_ffmpeg(self):
        async def boom(*a, **kw):
            raise FileNotFoundError("ffmpeg")
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", boom):
            self.assertEqual(await self.vod().tonemap(info(), 7), "")

    async def test_off_never_probes(self):
        with mock.patch.object(zvod, "VOD_TONEMAP", "off"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", self.proc(0)):
            self.assertEqual(await self.vod().tonemap(info(), 7), "")
            self.assertIs(zvod.tonemap_known(), False)
        self.assertEqual(self.calls, [])

    async def test_auto_same_as_gpu(self):
        with mock.patch.object(zvod, "VOD_TONEMAP", "auto"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", self.proc(0)):
            self.assertEqual(await self.vod().tonemap(info(), 7), "hdr10")

    async def test_sdr_and_dv5_no_probe_wait(self):
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", self.proc(0)):
            self.assertEqual(await self.vod().tonemap(info(tr="bt709", prim="bt709"), 7), "")
            self.assertEqual(await self.vod().tonemap(info(dv=8, compat=2, tr="bt709"), 7), "")
        self.assertEqual(self.calls, [])  # SDR titles never wait for (or start) the probe (1.2.1: DV5 has its own,
        # test_dv5pl121)

    async def test_title_failed_once_plain_after(self):
        v = self.vod()
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", self.proc(0)):
            self.assertEqual(await v.tonemap(info(), 7), "hdr10")
            v.tm_failed(7)
            v.tm_failed(7)
            self.assertEqual(await v.tonemap(info(), 7), "")
            self.assertEqual(await v.tonemap(info(), 8), "hdr10")

    async def test_watch_marks_opencl_failure(self):
        marked = []
        vod = SimpleNamespace(tmp=Path("/t"), port=1, key="k", persist=True, tm_failed=marked.append)
        for err, tm, want in ((b"[Parsed_tonemap_opencl_3 @ 0x1] OpenCL error -5", "hdr10", [7]),
                              (b"source: Connection refused", "hdr10", []),
                              (b"OpenCL error", "", [])):
            marked.clear()
            j = zvod.HlsJob(vod, SimpleNamespace(mid=7, name="x"), "transcode", info(), 0)
            j.tm = tm

            async def read(e=err):
                return e
            j.proc = SimpleNamespace(returncode=1, stderr=SimpleNamespace(read=read))
            await j._watch()
            self.assertEqual(marked, want, err)


class Env(unittest.TestCase):
    def test_env_values(self):
        root = str(Path(zvod.__file__).resolve().parents[1])
        for val, want in (("", "gpu"), ("gpu", "gpu"), ("AUTO", "auto"), ("off", "off"), ("cpu", "gpu"), (None, "gpu")):
            env = {k: v for k, v in os.environ.items() if k != "VOD_TONEMAP"}
            if val is not None:
                env["VOD_TONEMAP"] = val
            env["PYTHONPATH"] = root
            out = subprocess.run([sys.executable, "-c", "from zapp import vod; print(vod.VOD_TONEMAP)"],
                                 env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(out.stdout.strip(), want, (val, out.stderr[-300:]))


class Notes(unittest.TestCase):
    def test_native_plan(self):
        cap = zn.parse_cap(NO_HEVC)
        self.assertEqual(zn.pick_native(info(), cap)["hdr_warn"], "washed")  # default tm False: as before
        self.assertEqual(zn.pick_native(info(), cap, True)["hdr_warn"], "tonemapped")
        self.assertEqual(zn.pick_native(info(tr="arib-std-b67"), cap, True)["hdr_warn"], "tonemapped")
        self.assertEqual(zn.pick_native(info(dv=8, compat=1), cap, True)["hdr_warn"], "tonemapped")
        n = zn.pick_native(info(dv=5), zn.parse_cap(ONN.replace("dv5,", "")), False)  # onn / Fire without DV5 decoder
        self.assertEqual((n["mode"], n["hdr_warn"]), ("transcode", "dvcolors"))  # still plays, note kept (1.2.1:
        # tm is per title: True for DV5 only when the libplacebo probe passed, see test_dv5pl121)
        self.assertEqual(zn.pick_native(info(), zn.parse_cap(ONN), True)["hdr_warn"], "")  # direct: no note

    def test_web_note(self):
        self.assertEqual(zn.web_hdr(info(), True), {"hdr_src": "hdr10", "hdr_out": "sdr", "hdr_warn": "tonemapped"})
        self.assertEqual(zn.web_hdr(info(), False)["hdr_warn"], "washed")
        self.assertEqual(zn.web_hdr(info(dv=5), False), {"hdr_src": "dv5", "hdr_out": "sdr", "hdr_warn": "dvcolors"})
        self.assertEqual(zn.web_hdr(info(dv=10, compat=0), False)["hdr_warn"], "dvcolors")
        self.assertEqual(zn.web_hdr(info(dv=8, compat=1), True)["hdr_warn"], "tonemapped")
        self.assertIsNone(zn.web_hdr(info(tr="bt709", prim="bt709"), True))  # SDR transcode: nothing to say
        i = {"format": "mov,mp4", "video": {"codec": "h264", "pix_fmt": "yuv420p", "transfer": "smpte2084"}}
        i["auto"] = zvod.pick_mode(i)
        self.assertNotEqual(i["auto"], "transcode")
        # 1.1.2.1: an HDR title whose auto is remux / direct still gets the note (the web player shows it only when
        # switched to transcode by hand or by fallback)
        self.assertEqual(zn.web_hdr(i, True), {"hdr_src": "hdr10", "hdr_out": "sdr", "hdr_warn": "tonemapped"})
        self.assertEqual(zn.web_hdr(i, False)["hdr_warn"], "washed")
        i["video"] = {"codec": "h264", "pix_fmt": "yuv420p", "transfer": "bt709"}
        self.assertIsNone(zn.web_hdr(i, True))  # SDR remux: nothing to say
        self.assertIsNone(zn.web_hdr(None, True))


class Routes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.info = info()

        async def vinfo(mid, refresh=False, v=""):
            return dict(self.info)

        async def tonemap(i, mid=None):
            return zn.tonemap_src(i.get("video")) if self.tm else ""

        self.tm = True
        vod = SimpleNamespace(info=vinfo, tonemap=tonemap)
        self.st = SimpleNamespace(vod=vod, playback=SimpleNamespace(resume_of=lambda *a: None))

    def req(self, qs=b""):
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        return Request({"type": "http", "method": "GET", "path": "/api/vod/movies/5/info", "query_string": qs,
                        "headers": [], "path_params": {"mid": 5}, "app": SimpleNamespace(state=self.st),
                        "state": {"profile": 1}}, receive)

    async def get(self, qs=b""):
        return json.loads((await main.vod_info(self.req(qs))).body)

    async def test_web_gets_note(self):
        d = await self.get()
        self.assertEqual(d["hdr_tx"]["hdr_warn"], "tonemapped")
        self.assertNotIn("native", d)
        self.tm = False
        self.assertEqual((await self.get())["hdr_tx"]["hdr_warn"], "washed")
        self.info = info(dv=5)
        self.assertEqual((await self.get())["hdr_tx"]["hdr_warn"], "dvcolors")
        self.info = info(tr="bt709", prim="bt709")
        self.assertNotIn("hdr_tx", await self.get())

    async def test_web_note_remux_title(self):
        # 1.1.2.1: HDR title whose auto is remux / direct: hdr_tx still there (Toolbox shows it in transcode only)
        self.info = {**info(), "auto": "remux"}
        d = await self.get()
        self.assertEqual(d["hdr_tx"], {"hdr_src": "hdr10", "hdr_out": "sdr", "hdr_warn": "tonemapped"})
        self.info = {**info(), "auto": "direct"}
        self.assertEqual((await self.get())["hdr_tx"]["hdr_warn"], "tonemapped")
        self.info = {**info(tr="bt709", prim="bt709"), "auto": "remux"}
        self.assertNotIn("hdr_tx", await self.get())

    async def test_native_gets_tonemapped(self):
        d = await self.get(b"cap=" + NO_HEVC.encode())
        self.assertEqual(d["native"]["hdr_warn"], "tonemapped")
        self.assertNotIn("hdr_tx", d)  # native: the plan carries it

    async def test_old_vod_without_tonemap(self):
        self.st.vod = SimpleNamespace(info=self.st.vod.info)  # e.g. a stub pipeline: no tone-map, as before
        self.assertEqual((await self.get())["hdr_tx"]["hdr_warn"], "washed")


if __name__ == "__main__":
    unittest.main()
