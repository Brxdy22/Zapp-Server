"""Player toolbox stream info: /api/live/{cid}/info passes only whitelisted Dispatcharr status fields."""
import asyncio
import unittest

from zapp.live import Live, Remux, pick_stats


class Dc:
    def __init__(self, raw=None, fail=False):
        self.raw, self.fail, self.asked = raw, fail, []

    async def get_json(self, path, **kw):
        self.asked.append(path)
        if self.fail:
            raise RuntimeError("down")
        return self.raw


RAW = {"stream_name": "News HD", "m3u_profile_name": "Main", "video_codec": "h264", "resolution": "1920x1080",
       "source_fps": 25.0, "source_bitrate": 4800, "audio_codec": "ac3", "avg_bitrate": "4.6 Mbps",
       "url": "http://secret.example/u/p/1.ts", "clients": [{"ip_address": "10.0.0.2"}], "state": True,
       "m3u_profile_id": 7, "stream_id": 99}


def live(dc):
    lv = Live.__new__(Live)
    lv.dc, lv.jobs = dc, {}
    return lv


class PickStats(unittest.TestCase):
    def test_whitelist_only(self):
        out = pick_stats(RAW)
        self.assertNotIn("url", out)
        self.assertNotIn("clients", out)
        self.assertNotIn("stream_id", out)
        self.assertEqual(out["stream_name"], "News HD")
        self.assertEqual(out["source_bitrate"], 4800)

    def test_junk(self):
        self.assertEqual(pick_stats(None), {})
        self.assertEqual(pick_stats([1]), {})
        self.assertEqual(pick_stats({"video_codec": {"x": 1}, "source_fps": True}), {})


class Stats(unittest.TestCase):
    def test_with_job(self):
        lv = live(Dc(RAW))
        j = Remux.__new__(Remux)
        j.acopy, j.reconnecting = False, True
        lv.jobs["u1"] = j
        out = asyncio.run(lv.stats("u1"))
        self.assertEqual(out["audio_out"], "aac")
        self.assertTrue(out["reconnecting"])
        self.assertNotIn("url", out)
        self.assertEqual(lv.dc.asked, ["/proxy/ts/status/u1"])

    def test_dispatcharr_down_no_job(self):
        out = asyncio.run(live(Dc(fail=True)).stats("u2"))
        self.assertEqual(out, {"audio_out": None, "reconnecting": False})


if __name__ == "__main__":
    unittest.main()
