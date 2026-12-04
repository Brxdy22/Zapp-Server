"""F9 S7 (0.6-dev124): HDR / Dolby Vision gating in pick_native + hdr_src / hdr_out / hdr_warn, with the REAL caps
read on the 3 TVs 2026-12-02 (wiki zapp-f9-media3-plan "S1 BUILT"). Fire: `h` empty because its TV was off."""
import unittest

from zapp import native as zn
from test_native118 import info

ONN = ("v:h264,hevc,hevc10,av1,av110,vp9,vp910,mpeg2,dv4,dv5,dv8,dv9,dv10;a:aac,ac3,eac3,ac4,dts,dtshd,opus,flac,mp3;"
       "p:ac3,eac3;h:hdr10,hlg,hdr10p;c:mkv,mp4,ts,webm")
SONY = ("v:h264,hevc,hevc10,vp9,vp910,mpeg2,dv4,dv5,dv8,dv9;a:aac,ac3,eac3,dts,dtshd,opus,flac,mp3;"
        "p:ac3,eac3,eac3joc,ac4,dts,dtshd;h:dv,hdr10,hlg;c:mkv,mp4,ts,webm")
FIRE = "v:h264,hevc,hevc10,vp9,vp910,mpeg2,dv5,dv8,dv9;a:aac,ac3,eac3,opus,mp3;p:;h:;c:mkv,mp4,ts,webm"
FIRE_ON = FIRE.replace("h:;", "h:hdr10,hdr10p;")  # guess: Samsung TV on (no DV, no HLG listed)
SDRTV = FIRE.replace("h:;", "h:hlg;")  # a display that lists some HDR type but not HDR10


def pick(i, cap):
    return zn.pick_native(i, zn.parse_cap(cap))


class Real(unittest.TestCase):
    def check(self, i, cap, mode, reason, hdr, out, warn="", ok=True):
        n = pick(i, cap)
        self.assertEqual((n["mode"], n["reason"], n["ok"], n["hdr"], n["hdr_out"], n["hdr_warn"]),
                         (mode, reason, ok, hdr, out, warn), n)
        return n

    def test_dv5(self):
        i = info(dv=5, compat=0, tr=None)
        self.assertEqual(pick(i, ONN)["hdr_src"], "dv5")
        self.check(i, SONY, "direct", "ok", "dv", "dv")  # DV decoder + DV display
        self.check(i, ONN, "direct", "ok", "dv", "tonemap")  # dv5 decoder, no DV display: box maps it
        self.check(i, FIRE, "direct", "ok", "dv", "dv")  # TV off: `h` unknown, trust the decoder
        self.check(i, FIRE_ON, "direct", "ok", "dv", "tonemap")
        no = "v:h264,hevc,hevc10;a:aac,eac3;p:eac3;h:hdr10;c:mkv"
        self.check(i, no, "transcode", "dv5", "sdr", "sdr", "dvcolors")  # no dv5 decoder: nothing plays it right
        # DV5 + audio the TV cannot take: remux would drop the DV config (no base) -> transcode, flagged
        self.check(info(dv=5, compat=0, tr=None, acodec="truehd"), ONN, "transcode", "audio_truehd", "sdr", "sdr",
                   "dvcolors")

    def test_dv8(self):
        i = info(dv=8, compat=1)
        self.check(i, SONY, "direct", "ok", "dv", "dv")
        self.check(i, ONN, "direct", "ok", "dvbase", "hdr10")  # Media3 API 26+: HEVC decoder on a non-DV display
        self.check(i, FIRE, "direct", "ok", "dvbase", "hdr10")
        self.check(i, FIRE_ON, "direct", "ok", "dvbase", "hdr10")
        self.check(info(dv=8, compat=4, tr="arib-std-b67"), ONN, "direct", "ok", "dvbase", "hlg")  # 8.4 HLG
        self.check(info(dv=8, compat=4, tr="arib-std-b67"), FIRE_ON, "direct", "ok", "dvbase", "tonemap")
        self.check(info(dv=8, compat=2, tr=None), ONN, "direct", "ok", "dvbase", "sdr")  # 8.2 SDR base
        self.check(info(dv=8, compat=1, tr=None), ONN, "direct", "ok", "dvbase", "hdr10")  # base from compat id

    def test_dv7(self):
        # profile 7 (disc rips): no Media3 fallback and no dv7 decoder on any TV -> remux = plain HEVC HDR10 base
        i = info(dv=7, compat=6)
        for cap in (ONN, SONY, FIRE):
            n = self.check(i, cap, "remux", "dv7", "dvbase", "hdr10")
            self.assertEqual((n["audio"], n["ac"]), ("decode" if cap == FIRE else "pass", "copy"))  # dev126: E-AC-3 kept
        self.check(i, SONY.replace("dv9;", "dv9,dv7;"), "direct", "ok", "dv", "dv")  # a TV with a p7 decoder
        self.check(info(dv=7, compat=6, fmt="avi"), ONN, "remux", "dv7", "dvbase", "hdr10")
        self.check(i, ONN.replace("aac,", ""), "remux", "dv7", "dvbase", "hdr10")  # dev126: E-AC-3 copied, no AAC needed
        self.check(info(dv=7, compat=6, acodec="opus"), "v:hevc,hevc10;a:ac3;h:hdr10;c:mkv", "remux", "dv7,no_aac",
                   "dvbase", "hdr10", ok=False)

    def test_dv_other(self):
        self.check(info(dv=10, compat=1, codec="av1"), ONN, "direct", "ok", "dvbase", "hdr10")
        self.check(info(dv=10, compat=0, codec="av1"), ONN, "direct", "ok", "dv", "tonemap")
        self.check(info(dv=4, compat=2, tr=None), SONY, "direct", "ok", "dv", "dv")
        n = self.check(info(dovi=True), SONY, "transcode", "dv_unknown", "sdr", "sdr", "washed")
        self.assertEqual(n["hdr_src"], "dv")

    def test_hdr10_hlg(self):
        i = info()
        self.check(i, ONN, "direct", "ok", "hdr10", "hdr10")
        self.check(i, SONY, "direct", "ok", "hdr10", "hdr10")
        self.check(i, FIRE, "direct", "ok", "hdr10", "hdr10")  # `h` empty: not treated as no-HDR
        self.check(i, SDRTV, "direct", "ok", "hdr10", "tonemap")  # still direct: no transcode for a missing type
        self.check(i, "v:h264,hevc10;a:eac3;h:hdr10p;c:mkv", "direct", "ok", "hdr10", "hdr10")
        h = info(tr="arib-std-b67")
        self.check(h, ONN, "direct", "ok", "hlg", "hlg")
        self.check(h, SONY, "direct", "ok", "hlg", "hlg")
        self.check(h, FIRE, "direct", "ok", "hlg", "hlg")
        self.check(h, FIRE_ON, "direct", "ok", "hlg", "tonemap")
        self.check(info(codec="av1"), SONY, "transcode", "video_av110", "sdr", "sdr", "washed")
        self.check(info(tr=None, pix="yuv420p", codec="h264"), FIRE, "direct", "ok", "sdr", "sdr")
        self.assertEqual(pick(info(tr=None, pix="yuv420p", codec="h264"), FIRE)["hdr_src"], "sdr")

    def test_no_cap_unchanged(self):
        for raw in (None, "", "bad", "x" * 600):
            self.assertIsNone(zn.answer(info(dv=5, compat=0), raw))


if __name__ == "__main__":
    unittest.main()
