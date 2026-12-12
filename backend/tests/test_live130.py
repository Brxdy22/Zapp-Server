"""0.6-dev130: faster burst-end detection on live start (newest segment idle > BURST_IDLE, poll START_POLL)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import live
from zapp.live import Live

PL = "#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:2.0,\n1.ts\n#EXTINF:2.0,\n2.ts\n"


class CaughtUp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.job = SimpleNamespace(dir=self.dir, caught_up=False, started=time.time())
        self.lv = Live.__new__(Live)

    def tearDown(self):
        self.tmp.cleanup()

    def seg(self, name, age):
        p = self.dir / name
        p.write_bytes(b"x")
        t = time.time() - age
        os.utime(p, (t, t))

    def test_constants(self):
        self.assertEqual(live.BURST_IDLE, 0.25)  # dev143: 0.4 -> 0.25
        self.assertEqual(live.START_POLL, 0.1)
        self.assertEqual(live.GIVE_UP, 4)  # dev142: 12 -> 4 (LIVE_GIVE_UP)
        self.assertEqual(live.POLL, 1)  # upstream silence poll untouched

    def test_idle_half_second_is_caught_up(self):
        self.seg("1.ts", 0.9)
        self.seg("2.ts", 0.5)  # gap 0.4 s (burst), newest idle 0.5 s > 0.4
        self.assertTrue(self.lv._caught_up(self.job, PL))
        self.assertTrue(self.job.caught_up)

    def test_still_bursting(self):
        self.seg("1.ts", 0.3)
        self.seg("2.ts", 0.1)
        self.assertFalse(self.lv._caught_up(self.job, PL))

    def test_gap_between_last_two(self):
        self.seg("1.ts", 1.3)
        self.seg("2.ts", 0.05)
        self.assertTrue(self.lv._caught_up(self.job, PL))

    def test_give_up(self):
        self.seg("1.ts", 0.2)
        self.seg("2.ts", 0.1)
        self.job.started = time.time() - live.GIVE_UP - 1
        self.assertTrue(self.lv._caught_up(self.job, PL))


if __name__ == "__main__":
    unittest.main()
