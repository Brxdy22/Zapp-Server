"""1.2.1: Dolby Vision profile 5 / 10.0 (no base layer) reshaped + tone-mapped on transcode by libplacebo (Vulkan).
Probe once (only for a DV5 title), probe ok -> 'dv5' chain + hdr_warn tonemapped; probe failed / Vulkan missing /
VOD_TONEMAP=off -> plain chain + dvcolors (as before)."""
import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from starlette.requests import Request

from zapp import main, native as zn
from zapp import vod as zvod

from test_tonemap112 import NO_HEVC, ONN, SP, BT709, info, job, tags_of, vf_of, vid

PL = ("hwupload,libplacebo=apply_dolbyvision=1:tonemapping=bt.2390:colorspace=bt709:color_primaries=bt709:"
      "color_trc=bt709:range=tv:format=yuv420p,hwdownload,format=yuv420p")


def reset():
    zvod._TM.update(ok=None, task=None)
    zvod._PL.update(ok=None, task=None)


class Src(unittest.TestCase):
    def test_dv_flag(self):
        self.assertEqual(zn.tonemap_src(vid(dv=5)), "")  # default: probe not passed
        self.assertEqual(zn.tonemap_src(vid(dv=5), dv=True), "dv")
        self.assertEqual(zn.tonemap_src(vid(dv=5, tr=None), dv=True), "dv")  # untagged DV5: the RPU has the colours
        self.assertEqual(zn.tonemap_src(vid(dv=10, compat=0), dv=True), "dv")  # 10.0
        self.assertEqual(zn.tonemap_src(vid(dv=10, compat=0)), "")
        self.assertEqual(zn.tonemap_src(vid(dv=8, compat=1), dv=True), "hdr10")  # 8.1 keeps the OpenCL path
        self.assertEqual(zn.tonemap_src(vid(dv=10, compat=1), dv=True), "hdr10")  # 10.1: HDR10 base
        self.assertEqual(zn.tonemap_src(vid(dv=8, compat=2), dv=True), "")  # SDR base: nothing to do
        self.assertEqual(zn.tonemap_src(vid(), dv=True), "hdr10")
        self.assertEqual(zn.tonemap_src(vid(tr="bt709", prim="bt709"), dv=True), "")
        self.assertEqual(zn.tonemap_src(None, dv=True), "")


class Cmd(unittest.TestCase):
    def test_dv5_4k_libplacebo_chain(self):
        for enc in ("h264_nvenc", "libx264"):
            c = job(info(dv=5), tm="dv5")._cmd(enc)
            i = c.index("-i")
            self.assertEqual(c[c.index("-init_hw_device") + 1], "vulkan=vk")
            self.assertLess(c.index("-init_hw_device"), i)
            self.assertEqual(c[c.index("-filter_hw_device") + 1], "vk")
            self.assertEqual(vf_of(c), "scale=-2:1080," + PL + SP)  # scale first, then the GPU
            self.assertNotIn("opencl", " ".join(c))
            self.assertEqual(tags_of(c), BT709)
        self.assertIn("cuda", job(info(dv=5), tm="dv5")._cmd("h264_nvenc"))  # GPU decode stays

    def test_dv5_1080_no_scale(self):
        c = job(info(dv=5, h=1080), tm="dv5")._cmd("libx264")
        self.assertEqual(vf_of(c), PL + SP)

    def test_dv10_chain(self):
        self.assertIn("libplacebo=", vf_of(job(info(dv=10, compat=0), tm="dv5")._cmd("libx264")))

    def test_probe_failed_plain_chain(self):
        for i in (info(dv=5), info(dv=10, compat=0, h=1080)):
            c = job(i, tm="")._cmd("h264_nvenc")
            self.assertTrue(vf_of(c).endswith("format=yuv420p" + SP), vf_of(c))
            self.assertNotIn("-init_hw_device", c)
            self.assertNotIn("libplacebo", " ".join(c))
            self.assertEqual(tags_of(c), BT709)

    def test_remux_untouched(self):
        c = job(info(dv=5), mode="remux", tm="dv5")._cmd("copy")
        self.assertNotIn("-vf", c)
        self.assertNotIn("-init_hw_device", c)


class Probe(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset()
        self.calls = []

    def tearDown(self):
        reset()

    def proc(self, rc):
        calls = self.calls

        async def fake(*a, **kw):
            calls.append(a)
            await asyncio.sleep(0.01)

            async def w():
                return rc
            return SimpleNamespace(wait=w)
        return fake

    def vod(self):
        v = zvod.Vod.__new__(zvod.Vod)
        v.tm_bad = set()
        return v

    def run_with(self, rc, mode="gpu"):
        return (mock.patch.object(zvod, "VOD_TONEMAP", mode),
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", self.proc(rc)))

    async def test_probe_ok_dv5(self):
        v = self.vod()
        a, b = self.run_with(0)
        with a, b:
            r = await asyncio.gather(*(v.tonemap(info(dv=5), 7) for _ in range(4)))
            self.assertEqual(r, ["dv5"] * 4)
            self.assertEqual(await self.vod().tonemap(info(dv=10, compat=0), 8), "dv5")  # shared, cached
        self.assertEqual(len(self.calls), 1)
        a = self.calls[0]
        self.assertIn("vulkan=vk", a)
        self.assertIn("vk", a)
        self.assertIn("apply_dolbyvision=1", " ".join(a))
        self.assertNotIn("opencl=ocl", a)  # DV5 never starts the OpenCL probe

    async def test_probe_failed_dv5(self):
        v = self.vod()
        a, b = self.run_with(1)
        with a, b:
            self.assertEqual(await v.tonemap(info(dv=5), 7), "")
            self.assertEqual(await v.tonemap(info(dv=5), 7), "")
        self.assertEqual(len(self.calls), 1)
        self.assertIs(zvod._PL["ok"], False)

    async def test_probe_missing_ffmpeg(self):
        async def boom(*a, **kw):
            raise FileNotFoundError("ffmpeg")
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), \
                mock.patch.object(zvod.asyncio, "create_subprocess_exec", boom):
            self.assertEqual(await self.vod().tonemap(info(dv=5), 7), "")

    async def test_off_never_probes(self):
        a, b = self.run_with(0, "off")
        with a, b:
            self.assertEqual(await self.vod().tonemap(info(dv=5), 7), "")
        self.assertEqual(self.calls, [])

    async def test_other_titles_never_start_pl_probe(self):
        a, b = self.run_with(0)
        with a, b:
            self.assertEqual(await self.vod().tonemap(info(), 7), "hdr10")
            self.assertEqual(await self.vod().tonemap(info(dv=8, compat=1), 7), "hdr10")
            self.assertEqual(await self.vod().tonemap(info(dv=8, compat=2, tr="bt709"), 7), "")
            self.assertEqual(await self.vod().tonemap(info(tr="bt709", prim="bt709"), 7), "")
        self.assertEqual(len(self.calls), 1)
        self.assertIn("opencl=ocl", self.calls[0])
        self.assertIsNone(zvod._PL["ok"])

    async def test_opencl_failed_dv5_still_ok(self):
        # the two probes are independent: OpenCL down does not stop the Vulkan path (and back)
        zvod._TM["ok"] = False
        a, b = self.run_with(0)
        with a, b:
            self.assertEqual(await self.vod().tonemap(info(dv=5), 7), "dv5")
            self.assertEqual(await self.vod().tonemap(info(), 8), "")

    async def test_title_failed_once_plain_after(self):
        v = self.vod()
        a, b = self.run_with(0)
        with a, b:
            self.assertEqual(await v.tonemap(info(dv=5), 7), "dv5")
            v.tm_failed(7)
            self.assertEqual(await v.tonemap(info(dv=5), 7), "")
            self.assertEqual(await v.tonemap(info(dv=5), 8), "dv5")

    async def test_watch_marks_vulkan_failure(self):
        marked = []
        vod = SimpleNamespace(tmp=Path("/t"), port=1, key="k", persist=True, tm_failed=marked.append)
        for err, tm, want in ((b"[AVHWDeviceContext @ 0x1] Vulkan: VK_ERROR_DEVICE_LOST", "dv5", [7]),
                              (b"[Parsed_libplacebo_1 @ 0x1] Failed to create placebo renderer", "dv5", [7]),
                              (b"source: Connection refused", "dv5", []),
                              (b"OpenCL error -5", "dv5", []),  # not this job's device
                              (b"Vulkan error", "hdr10", []),
                              (b"Vulkan error", "", [])):
            marked.clear()
            j = zvod.HlsJob(vod, SimpleNamespace(mid=7, name="x"), "transcode", info(dv=5), 0)
            j.tm = tm

            async def read(e=err):
                return e
            j.proc = SimpleNamespace(returncode=1, stderr=SimpleNamespace(read=read))
            await j._watch()
            self.assertEqual(marked, want, err)


class Notes(unittest.TestCase):
    def test_native_warn(self):
        cap = zn.parse_cap(ONN.replace("dv5,", ""))  # onn / Fire without a DV5 decoder -> transcode
        n = zn.pick_native(info(dv=5), cap, True)  # tm True = this title's transcode is tone-mapped (probe ok)
        self.assertEqual((n["mode"], n["reason"], n["hdr_warn"], n["hdr_out"]), ("transcode", "dv5", "tonemapped", "sdr"))
        n = zn.pick_native(info(dv=5), cap, False)  # probe failed: as before
        self.assertEqual((n["mode"], n["hdr_warn"]), ("transcode", "dvcolors"))
        self.assertEqual(zn.pick_native(info(dv=5), zn.parse_cap(NO_HEVC), True)["hdr_warn"], "tonemapped")
        self.assertEqual(zn.pick_native(info(dv=5), zn.parse_cap(ONN), True)["hdr_warn"], "")  # DV5 decoder: no transcode
        self.assertEqual(zn.pick_native(info(dv=5), zn.parse_cap(ONN), True)["mode"], "direct")

    def test_web_warn(self):
        self.assertEqual(zn.web_hdr(info(dv=5), True), {"hdr_src": "dv5", "hdr_out": "sdr", "hdr_warn": "tonemapped"})
        self.assertEqual(zn.web_hdr(info(dv=5), False)["hdr_warn"], "dvcolors")
        self.assertEqual(zn.web_hdr(info(dv=10, compat=0), True)["hdr_warn"], "tonemapped")
        self.assertEqual(zn.web_hdr(info(dv=10, compat=0), False)["hdr_warn"], "dvcolors")
        self.assertEqual(zn.web_hdr(info(dv=8, compat=2, tr="bt709"), True)["hdr_warn"], "washed")  # SDR base: unchanged


class Routes(unittest.IsolatedAsyncioTestCase):
    """/info end to end with the real Vod.tonemap and a faked probe result."""

    def setUp(self):
        reset()
        self.info = info(dv=5)

        async def vinfo(mid, refresh=False, v=""):
            return dict(self.info)

        v = zvod.Vod.__new__(zvod.Vod)
        v.tm_bad = set()
        v.info = vinfo
        self.st = SimpleNamespace(vod=v, playback=SimpleNamespace(resume_of=lambda *a: None))

    def tearDown(self):
        reset()

    def req(self, qs=b""):
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        return Request({"type": "http", "method": "GET", "path": "/api/vod/movies/5/info", "query_string": qs,
                        "headers": [], "path_params": {"mid": 5}, "app": SimpleNamespace(state=self.st),
                        "state": {"profile": 1}}, receive)

    async def get(self, qs=b""):
        return json.loads((await main.vod_info(self.req(qs))).body)

    async def probe(self, ok):
        async def fake():
            zvod._PL["ok"] = ok
            return ok
        return fake

    async def test_ok(self):
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), mock.patch.object(zvod, "_pl_probe", await self.probe(True)):
            self.assertEqual((await self.get())["hdr_tx"]["hdr_warn"], "tonemapped")
            cap = ONN.replace("dv5,", "").encode()
            self.assertEqual((await self.get(b"cap=" + cap))["native"]["hdr_warn"], "tonemapped")

    async def test_failed(self):
        with mock.patch.object(zvod, "VOD_TONEMAP", "gpu"), mock.patch.object(zvod, "_pl_probe", await self.probe(False)):
            self.assertEqual((await self.get())["hdr_tx"]["hdr_warn"], "dvcolors")
            cap = ONN.replace("dv5,", "").encode()
            self.assertEqual((await self.get(b"cap=" + cap))["native"]["hdr_warn"], "dvcolors")


if __name__ == "__main__":
    unittest.main()
