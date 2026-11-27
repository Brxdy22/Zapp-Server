"""0.6-dev80.2 live seek back: the served window must hold a 60 s rewind behind the player's live point (hls.js sits
12-18 s behind the newest segment, the seek bar keeps a 4 s pad from the oldest one), with the same disk budget."""
import unittest

from zapp import live


def _playlist(n: int, start: int = 100) -> str:
    out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{start}"]
    for s in range(start, start + n):
        out += ["#EXTINF:2.000000,", f"{s}.ts"]
    return "\n".join(out) + "\n"


class LiveWindow(unittest.TestCase):
    def test_window_holds_60s_rewind(self):
        window = live.LIVE_SEGS * 2  # ~2 s segments (-hls_time 2)
        safe_sync, pad = 18, 4  # 'safe' latency preset, seek bar pad (frontend liveseek.js EDGE_PAD)
        self.assertGreaterEqual(window - safe_sync - pad, 60)
        self.assertLessEqual(live.LIVE_SEGS, live.LIST_SIZE)

    def test_fallback_cap_fits_old_tmpfs(self):
        # tmp size unknown: the old per-channel cap (4 channels fit 512 MB)
        self.assertEqual(live.SEG_CAP, 110 << 20)
        self.assertLessEqual(4 * live.SEG_CAP, 512 << 20)

    def test_served_playlist_is_sliding_window(self):
        text = live._compose(_playlist(live.LIST_SIZE), live.LIVE_SEGS)
        self.assertEqual(text.count("#EXTINF"), live.LIVE_SEGS)
        self.assertNotIn("#EXT-X-ENDLIST", text)
        self.assertIn(f"#EXT-X-MEDIA-SEQUENCE:{100 + live.LIST_SIZE - live.LIVE_SEGS}", text)


if __name__ == "__main__":
    unittest.main()
