"""0.6-dev142: faster live zap. GIVE_UP 12 -> 4 s (LIVE_GIVE_UP env, 2..30): a long upstream backlog burst no longer
holds the first playlist. One INFO line per cold start says how long it waited and why (paced / give-up)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zapp import live
from zapp.live import Live

PL1 = "#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:2.0,\n1.ts\n"


class GiveUpEnv(unittest.TestCase):
    def test_default_is_4(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LIVE_GIVE_UP", None)
            self.assertEqual(live._env_int("LIVE_GIVE_UP", 4, 2, 30), 4)
        if "LIVE_GIVE_UP" not in os.environ:
            self.assertEqual(live.GIVE_UP, 4)

    def test_env_value_and_clamp(self):
        for raw, want in (("6", 6), ("1", 2), ("0", 2), ("99", 30), ("x", 4), ("", 4), ("12", 12)):
            with mock.patch.dict(os.environ, {"LIVE_GIVE_UP": raw}):
                self.assertEqual(live._env_int("LIVE_GIVE_UP", 4, 2, 30), want, raw)

    def test_source_wires_env(self):
        src = Path(live.__file__).read_text()
        self.assertIn('GIVE_UP = _env_int("LIVE_GIVE_UP", 4, 2, 30)', src)

    def test_other_start_constants_untouched(self):
        self.assertEqual(live.BURST_IDLE, 0.25)  # dev143: 0.4 -> 0.25
        self.assertEqual(live.START_POLL, 0.1)
        self.assertEqual(live.POLL, 1)
        self.assertEqual(live.WAIT, 15)
        self.assertLess(live.GIVE_UP, live.WAIT)  # give-up always before the cold start wait ends


class CaughtUp142(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.job = SimpleNamespace(dir=self.dir, caught_up=False, started=time.time(), name="Ch")
        self.lv = Live.__new__(Live)

    def tearDown(self):
        self.tmp.cleanup()

    def seg(self, name, age):
        p = self.dir / name
        p.write_bytes(b"x")
        t = time.time() - age
        os.utime(p, (t, t))

    def test_bursting_before_give_up_waits(self):
        self.seg("1.ts", 0.1)
        self.job.started = time.time() - (live.GIVE_UP - 1)
        self.assertFalse(self.lv._caught_up(self.job, PL1))

    def test_bursting_past_give_up_serves(self):
        self.seg("1.ts", 0.1)
        self.job.started = time.time() - live.GIVE_UP - 0.2
        with self.assertLogs("zapp.live", "INFO") as cm:
            self.assertTrue(self.lv._caught_up(self.job, PL1))
        self.assertTrue(any("live ready" in m and "give-up" in m for m in cm.output))

    def test_dev130_ok_case_now_gives_up(self):
        # 5 s into a burst: dev141 (12 s) still waited, dev142 serves
        self.seg("1.ts", 0.05)
        self.job.started = time.time() - 5
        self.assertTrue(self.lv._caught_up(self.job, PL1))

    def test_paced_logs_once(self):
        self.seg("1.ts", 1.0)
        with self.assertLogs("zapp.live", "INFO") as cm:
            self.assertTrue(self.lv._caught_up(self.job, PL1))
        self.assertEqual(sum("live ready" in m and "paced" in m for m in cm.output), 1)
        with mock.patch.object(live.log, "info") as info:
            self.assertTrue(self.lv._caught_up(self.job, PL1))  # caught up: fast path, no log, no stat
            info.assert_not_called()

    def test_no_segment_yet_past_give_up(self):
        # give-up never serves an empty first playlist (upstream slower than GIVE_UP: wait for the first segment)
        self.job.started = time.time() - live.GIVE_UP - 1
        self.assertFalse(self.lv._caught_up(self.job, "#EXTM3U\n"))
        self.assertFalse(self.lv._caught_up(self.job, ""))
        self.assertFalse(self.job.caught_up)
        self.seg("1.ts", 0.05)
        self.assertTrue(self.lv._caught_up(self.job, PL1))  # first segment in: served at once

    def test_ready_without_name(self):
        j = SimpleNamespace(started=time.time() - 1)
        with self.assertLogs("zapp.live", "INFO"):
            live._ready(j, "paced", 3)


if __name__ == "__main__":
    unittest.main()
