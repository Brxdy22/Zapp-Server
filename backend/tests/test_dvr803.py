"""0.6-dev80.3 live DVR window: LIVE_DVR_SECONDS (default 600) of segments behind the live point, a per-channel
byte cap from the tmp dir size (VOD reserve kept, live slots + one leaving channel), LIVE_CHANNEL_MB override,
oldest segments dropped over the cap, a job's segments removed on stop."""
import asyncio
import importlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zapp import live

MB = 1 << 20


class Window(unittest.TestCase):
    def test_default_ten_minutes(self):
        self.assertEqual(live.DVR_SECONDS, 600)
        self.assertEqual(live.LIVE_SEGS, 310)
        self.assertEqual(live.LIST_SIZE, 311)
        # seekable behind the live point with the 'safe' preset (18 s) and the 4 s pad: >= 10 min
        self.assertGreaterEqual(live.LIVE_SEGS * live.SEG_SECS - 18 - 4, 598)

    def test_env_override_and_bounds(self):
        try:
            for val, want in (("300", 300), ("10", 60), ("99999", 7200), ("junk", 600), ("", 600)):
                with mock.patch.dict(os.environ, {"LIVE_DVR_SECONDS": val}):
                    m = importlib.reload(live)
                    self.assertEqual(m.DVR_SECONDS, want, val)
                    self.assertEqual(m.LIST_SIZE, m.LIVE_SEGS + 1)
        finally:
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("LIVE_DVR_SECONDS", None)
                importlib.reload(live)


class Cap(unittest.TestCase):
    def test_from_tmpfs_size(self):
        # today's 512 MB tmpfs: 128 MB reserve for VOD, 384 MB over 2 slots + 1 leaving
        self.assertEqual(live.channel_cap(512 * MB, 2), 128 * MB)
        # 2560 MB: 256 MB VOD, 2304 / 3 = 768 MB per channel (10 min up to ~10 Mbit/s)
        self.assertEqual(live.channel_cap(2560 * MB, 2), 768 * MB)
        # no live cap (0): planned as 4 channels + 1
        self.assertEqual(live.channel_cap(2560 * MB, 0), 2304 * MB // 5)
        # unknown size: old default; tiny tmpfs: floor
        self.assertEqual(live.channel_cap(0, 2), live.SEG_CAP)
        self.assertEqual(live.channel_cap(100 * MB, 2), live.CAP_MIN)

    def test_env_mb_wins(self):
        self.assertEqual(live.channel_cap(512 * MB, 2, "300"), 300 * MB)
        self.assertEqual(live.channel_cap(512 * MB, 2, "bad"), 128 * MB)
        self.assertEqual(live.channel_cap(512 * MB, 2, "0"), 128 * MB)

    def test_slots_x_cap_fit_budget(self):
        for total in (512 * MB, 1024 * MB, 2560 * MB, 8192 * MB):
            for slots in (1, 2, 3, 4):
                cap = live.channel_cap(total, slots)
                self.assertLessEqual((slots + 1) * cap, total - min(live.VOD_RESERVE, total // 4))


class Prune(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, True)

    def test_oldest_go_over_cap(self):
        class J:
            dir = self.tmp
            past = []
            min_seq = None
        for s in range(100, 110):
            (self.tmp / f"{s}.ts").write_bytes(b"x" * 1000)
        live._prune(J, cap=4500)  # room for 4 segments
        self.assertEqual(J.min_seq, 106)
        sizes = {s: (self.tmp / f"{s}.ts").stat().st_size for s in range(100, 110)}
        self.assertTrue(all(sizes[s] == 0 for s in range(100, 106)))
        self.assertTrue(all(sizes[s] == 1000 for s in range(106, 110)))
        # under the cap: untouched
        J.min_seq = None
        live._prune(J, cap=10 ** 9)
        self.assertIsNone(J.min_seq)


class Stop(unittest.TestCase):
    def test_segments_removed_even_if_ffmpeg_teardown_fails(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            class Dc:
                http = type("H", (), {"headers": {}})()
            job = live.Remux(Dc(), "u1", tmp)
            job.dir.mkdir(parents=True)
            (job.dir / "1.ts").write_bytes(b"x" * 100)

            class P:
                returncode = None

                def terminate(self):
                    raise ProcessLookupError("gone")
            job.proc = P()
            with self.assertRaises(ProcessLookupError):
                asyncio.run(job.stop())
            self.assertFalse(job.dir.exists())
        finally:
            shutil.rmtree(tmp, True)


class Table(unittest.TestCase):
    def test_cap_from_tmp_and_split_when_over(self):
        tmp = tempfile.mkdtemp()

        async def go():
            with mock.patch.object(live.shutil, "disk_usage", return_value=type("U", (), {"total": 512 * MB})()):
                lv = live.Live(None, Path(tmp) / "live")
            try:
                self.assertEqual(lv.cap, 128 * MB)
                self.assertEqual(lv.cap_now(), 128 * MB)
                lv.jobs = {f"c{i}": object() for i in range(6)}  # more jobs than planned (no live cap)
                self.assertEqual(lv.cap_now(), 384 * MB // 6)
            finally:
                lv.reaper.cancel()
        try:
            asyncio.run(go())
        finally:
            shutil.rmtree(tmp, True)


if __name__ == "__main__":
    unittest.main()
