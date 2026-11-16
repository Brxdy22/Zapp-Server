"""Guide time parse (guide.utc, _parse): every programme time ends up UTC with a Z."""
import unittest

from zapp.guide import _parse, utc


class Utc(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(utc("2026-11-16T20:00:00Z"), "2026-11-16T20:00:00Z")
        self.assertEqual(utc("2026-11-16T20:00:00+00:00"), "2026-11-16T20:00:00Z")
        self.assertEqual(utc("2026-11-16T15:00:00-05:00"), "2026-11-16T20:00:00Z")  # offset applied
        self.assertEqual(utc("2026-11-16T20:00:00"), "2026-11-16T20:00:00Z")  # no offset = UTC
        self.assertEqual(utc("2026-11-16 20:00:00.123456Z"), "2026-11-16T20:00:00Z")
        self.assertEqual(utc("2026-03-29T01:30:00+01:00"), "2026-03-29T00:30:00Z")  # DST edge
        for bad in (None, "", "soon", 5):
            self.assertIsNone(utc(bad))

    def test_parse_skips_bad_and_sorts(self):
        d = {"data": [
            {"tvg_id": "a", "title": "B", "start_time": "2026-11-16T21:00:00", "end_time": "2026-11-16T22:00:00"},
            {"tvg_id": "a", "title": "A", "start_time": "2026-11-16T15:00:00-05:00", "end_time": "2026-11-16T21:00:00Z"},
            {"tvg_id": "a", "title": "bad", "start_time": "x", "end_time": "2026-11-16T22:00:00"},
            {"tvg_id": "a", "title": "neg", "start_time": "2026-11-16T22:00:00", "end_time": "2026-11-16T21:00:00"},
        ]}
        out = _parse(d, [{"id": 1, "uuid": "u", "tvg_id": "a"}])
        self.assertEqual([(p["title"], p["start"]) for p in out["1"]], [("A", "2026-11-16T20:00:00Z"), ("B", "2026-11-16T21:00:00Z")])


if __name__ == "__main__":
    unittest.main()
