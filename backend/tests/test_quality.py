"""Probe quality badges (dev49): flag parser (smpte2084 -> HDR10, arib-std-b67 -> HLG, DOVI side data -> DV,
10-bit alone -> nothing, 6 ch -> 5.1), tile / title chips (cap 2), the vod_quality store + old probe backfill
(no probe), the ffprobe entries and the probe -> flags hook, and the quiet refresh of cached bodies."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zapp import db, quality as zq, vod as zvod
from zapp.main import _quality_setup


def info(h=1080, w=1920, tr=None, dovi=False, ch=2, pix="yuv420p", mid=5, tracks=True):
    v = {"codec": "hevc", "pix_fmt": pix, "width": w, "height": h, "transfer": tr}
    if dovi:
        v["dovi"] = True
    out = {"id": mid, "video": v, "audio": {"codec": "aac", "channels": ch}}
    if tracks:
        out["tracks"] = {"audio": [{"i": 0, "channels": ch, "default": True}], "subs": []}
    return out


class Parser(unittest.TestCase):
    def test_hdr10(self):
        self.assertEqual(zq.flags(info(tr="smpte2084", pix="yuv420p10le")), ["HDR10"])

    def test_hlg(self):
        self.assertEqual(zq.flags(info(tr="arib-std-b67", pix="yuv420p10le")), ["HLG"])

    def test_dovi(self):
        self.assertEqual(zq.flags(info(dovi=True)), ["DV"])
        self.assertEqual(zq.flags(info(h=2160, w=3840, tr="smpte2084", dovi=True, ch=8)), ["4K", "DV", "HDR10", "7.1"])
        s = {"codec_type": "video", "side_data_list": [{"side_data_type": "DOVI configuration record"}]}
        self.assertTrue(zq.is_dovi(s))
        self.assertTrue(zq.video_extra(s)["dovi"])
        self.assertFalse(zq.is_dovi({"side_data_list": [{"side_data_type": "DisplayMatrix"}]}))
        self.assertNotIn("dovi", zq.video_extra({"color_transfer": "bt709"}))

    def test_ten_bit_alone_is_not_hdr(self):
        self.assertEqual(zq.flags(info(pix="yuv420p10le")), [])
        self.assertEqual(zq.flags(info(pix="yuv420p10le", tr="bt709")), [])

    def test_audio(self):
        self.assertEqual(zq.flags(info(ch=6)), ["5.1"])
        self.assertEqual(zq.flags(info(ch=8)), ["7.1"])
        self.assertEqual(zq.flags(info(ch=2)), [])
        # default audio track wins over the first stream
        i = info(ch=2)
        i["tracks"]["audio"] = [{"channels": 2}, {"channels": 6, "default": True}]
        self.assertEqual(zq.flags(i), ["5.1"])

    def test_4k_and_old_rows(self):
        self.assertEqual(zq.flags(info(h=2160, w=3840)), ["4K"])
        self.assertEqual(zq.flags(info(h=1606, w=3840)), ["4K"])  # scope 4K
        self.assertEqual(zq.flags(info(h=1080, w=1920)), [])
        old = {"id": 1, "video": {"width": 3840, "height": 2160, "pix_fmt": "yuv420p10le"},
               "audio": {"channels": 6}}  # pre-dev49 cached probe: no transfer, no tracks
        self.assertEqual(zq.flags(old), ["4K", "5.1"])
        self.assertEqual(zq.flags(None), [])
        self.assertEqual(zq.flags({"video": None, "audio": None}), [])

    def test_chips(self):
        self.assertEqual(zq.tile(("4K", "DV", "HDR10", "5.1")), ["4K", "DV"])
        self.assertEqual(zq.tile(("HLG", "5.1")), ["HDR"])
        self.assertEqual(zq.tile(("5.1",)), [])  # audio never on a tile
        self.assertEqual(zq.tile(("HDR10",), "4K"), ["4K", "HDR"])  # name flag + probe
        self.assertLessEqual(len(zq.tile(("4K", "DV", "HDR10", "HLG", "7.1"), "4K")), 2)
        self.assertEqual(zq.page(("4K", "DV", "HDR10", "7.1")), ["4K", "DV", "7.1"])
        self.assertEqual(zq.page(("HDR10", "5.1"), "4K"), ["4K", "HDR10", "5.1"])
        self.assertEqual(zq.page(()), [])


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_put_note_reload(self):
        q = zq.Quality(self.conn)
        seen = []
        q.on_change.append(lambda k, i: seen.append((k, i)))
        self.assertTrue(q.note(info(mid=7, tr="smpte2084", ch=6)))
        self.assertFalse(q.note(info(mid=7, tr="smpte2084", ch=6)))  # unchanged: no write, no refresh
        ep = info(mid="e42", h=2160, w=3840, dovi=True)
        ep["sid"] = 9
        self.assertTrue(q.note(ep))
        self.assertEqual(seen, [("movie", 7), ("episode", 42), ("series", 9)])
        q2 = zq.Quality(self.conn)  # reload from vod_quality
        self.assertEqual(q2.get("movie", 7), ("HDR10", "5.1"))
        self.assertEqual(q2.get("series", 9), ("4K", "DV"))
        # source last played has no flags: the badge goes (positive only, never "SDR")
        self.assertTrue(q2.note(info(mid=7)))
        self.assertEqual(q2.get("movie", 7), ())
        self.assertIsNone(self.conn.execute("SELECT 1 FROM vod_quality WHERE kind='movie' AND id=7").fetchone())

    def test_apply_lean(self):
        q = zq.Quality(self.conn)
        q.put("movie", 1, ("4K",))
        q.put("movie", 2, ("HDR10", "5.1"))
        q.put("movie", 3, ("5.1",))
        c1 = q.apply({"id": 1, "q": "4K"}, "movie", 1)
        self.assertNotIn("qs", c1)  # probe adds nothing to the name flag: payload unchanged
        self.assertEqual(q.apply({"id": 2, "q": "4K"}, "movie", 2)["qs"], ["4K", "HDR"])
        self.assertNotIn("qs", q.apply({"id": 3}, "movie", 3))
        self.assertNotIn("qs", q.apply({"id": 4}, "movie", 4))

    def test_backfill_no_probe(self):
        rows = {"vodinfo:5": info(mid=5, h=2160, w=3840, ch=6, tracks=False),
                "vodinfo:5@2": info(mid=5, ch=8),  # per source copy: skipped
                "vodinfo:6": info(mid=6),  # nothing to badge
                "vodinfo:e11": info(mid="e11", ch=6),
                "vodinfo:x": {"id": "x"}}
        for k, v in rows.items():
            self.conn.execute("INSERT INTO cache (key, value, fetched) VALUES (?, ?, 0)", (k, json.dumps(v)))
        self.conn.execute("INSERT INTO cache (key, value, fetched) VALUES ('vodinfo:7', 'not json', 0)")
        self.conn.execute("INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) "
                          "VALUES (1, 'episode', 11, 3, 'S', 1, 2, 0)")
        q = zq.Quality(self.conn)
        q.put("movie", 99, ("HDR10",), notify=False)
        self.assertEqual(q.backfill(), 3)
        self.assertEqual(q.get("movie", 5), ("4K", "5.1"))
        self.assertEqual(q.get("movie", 6), ())
        self.assertEqual(q.get("episode", 11), ("5.1",))
        self.assertEqual(q.get("series", 3), ("5.1",))
        self.assertEqual(q.backfill(), 0)  # idempotent
        self.conn.execute("INSERT INTO cache (key, value, fetched) VALUES ('vodinfo:99', ?, 0)",
                          (json.dumps(info(mid=99, ch=6)),))
        self.assertEqual(q.backfill(), 0)  # a title with flags keeps its newer probe flags
        self.assertEqual(q.get("movie", 99), ("HDR10",))


class Proc:
    def __init__(self, out):
        self.out = out
        self.returncode = 0

    async def communicate(self):
        return self.out, b""

    def kill(self):
        pass

    async def wait(self):
        return 0


class ProbeHook(unittest.TestCase):
    def test_probe_entries_and_flags(self):
        async def go():
            tmp = tempfile.TemporaryDirectory()
            conn = db.connect(Path(tmp.name))
            v = zvod.Vod(None, conn, Path(tmp.name) / "vod", 0)
            v.quality = zq.Quality(conn)
            out = json.dumps({"format": {"format_name": "matroska,webm", "duration": "100"}, "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "hevc", "pix_fmt": "yuv420p10le", "width": 3840,
                 "height": 2160, "color_transfer": "smpte2084", "color_primaries": "bt2020",
                 "side_data_list": [{"side_data_type": "DOVI configuration record"}]},
                {"index": 1, "codec_type": "audio", "codec_name": "eac3", "channels": 6,
                 "disposition": {"default": 1}}]}).encode()
            args = []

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
                    i = await v._probe(5)
                    v._note(i)
            finally:
                v.reaper.cancel()
                conn.close()
                tmp.cleanup()
            ent = args[0][args[0].index("-show_entries") + 1]
            self.assertIn("color_transfer", ent)
            self.assertIn("color_primaries", ent)
            self.assertIn("stream_side_data=side_data_type", ent)
            self.assertEqual(i["video"]["transfer"], "smpte2084")
            self.assertTrue(i["video"]["dovi"])
            self.assertEqual(v.quality.get("movie", 5), ("4K", "DV", "HDR10", "5.1"))
        asyncio.run(go())


class Refresh(unittest.TestCase):
    def test_change_drops_bodies_quietly(self):
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        bumped = []

        def cat():
            return SimpleNamespace(gen=0, bodies=SimpleNamespace(clear=lambda: bumped.append("clear")),
                                   on_bump=[lambda: bumped.append("on_bump")])
        st = SimpleNamespace(db=conn, vod=SimpleNamespace(), catalog=cat(), series=cat(),
                             tmdb=SimpleNamespace(bodies={"d5": 1, "d6": 1}), shows=SimpleNamespace(bodies={"s3": 1}),
                             shelves=SimpleNamespace(_bumped=lambda: bumped.append("warm")))
        try:
            _quality_setup(st)
            self.assertIs(st.vod.quality, st.quality)
            st.quality.note(info(mid=5, tr="smpte2084"))
            self.assertEqual(st.catalog.gen, 1)
            self.assertEqual(st.series.gen, 0)
            self.assertNotIn("d5", st.tmdb.bodies)
            self.assertIn("d6", st.tmdb.bodies)
            self.assertNotIn("on_bump", bumped)  # no theme sync for a badge
            self.assertIn("warm", bumped)
            ep = info(mid="e1", ch=6)
            ep["sid"] = 3
            st.quality.note(ep)
            self.assertEqual(st.series.gen, 1)
            self.assertNotIn("s3", st.shows.bodies)
        finally:
            conn.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
