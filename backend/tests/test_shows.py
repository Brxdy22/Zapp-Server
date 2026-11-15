"""Series episode freshness: adaptive Dispatcharr refresh_interval, "Refresh episodes" (forced, rate-limited)."""
import asyncio
import datetime
import sqlite3
import unittest

import httpx

from zapp import shows
from zapp.shows import ACTIVE_H, REFRESH_H, Shows, refresh_hours

D = datetime.date(2026, 11, 15)


class RefreshHours(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(refresh_hours([], "", "", D), REFRESH_H)  # nothing known
        self.assertEqual(refresh_hours(["2026-11-09"], today=D), ACTIVE_H)  # weekly show
        self.assertEqual(refresh_hours(["2026-11-22"], today=D), ACTIVE_H)  # upcoming episode listed
        self.assertEqual(refresh_hours(["2019-01-01", "bad", None and ""], today=D), REFRESH_H)
        self.assertEqual(refresh_hours([], "2026-10-20", "Ended", D), ACTIVE_H)  # TMDB last air 26 days ago
        self.assertEqual(refresh_hours([], "2026-09-01", "Ended", D), REFRESH_H)
        self.assertEqual(refresh_hours([], "2026-09-01", "Returning Series", D), ACTIVE_H)  # mid-season break
        self.assertEqual(refresh_hours([], "2026-01-01", "Returning Series", D), REFRESH_H)
        self.assertEqual(refresh_hours(["2026-11-01T00:00:00Z"], today=D), ACTIVE_H)  # timestamps


class FakeDc:
    def __init__(self, status=200):
        self.calls = []
        self.status = status

    async def get(self, path, params=None, **kw):
        self.calls.append((path, dict(params or {})))
        req = httpx.Request("GET", "http://d" + path)
        if self.status != 200:
            return httpx.Response(self.status, request=req, headers={"Retry-After": "30"})
        return httpx.Response(200, request=req, json={
            "name": "Show", "episodes": {"1": [
                {"id": 11, "uuid": "u11", "season_number": 1, "episode_number": 1, "air_date": "2026-11-08"},
                {"id": 12, "uuid": "u12", "season_number": 1, "episode_number": 2, "air_date": "2026-11-15"}]}})


class FakeTmdb:
    on = False


def mk(dc):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, poster TEXT, tmdb_id INTEGER)")
    db.execute("INSERT INTO series VALUES (5, NULL, NULL)")
    return Shows(dc, db, FakeTmdb(), None)


class Refresh(unittest.TestCase):
    def test_adaptive_interval_after_first_fetch(self):
        dc = FakeDc()
        s = mk(dc)
        asyncio.run(s._fetch(5))
        self.assertEqual(dc.calls[0][1], {"refresh_interval": REFRESH_H})  # nothing known yet
        asyncio.run(s._fetch(5))
        # newest episode aired within 30 days of today (dates in the fake are recent relative to 2026-11)
        want = refresh_hours(["2026-11-08", "2026-11-15"])
        self.assertEqual(dc.calls[1][1], {"refresh_interval": want})

    def test_force_drops_caches_and_limits(self):
        dc = FakeDc()
        s = mk(dc)
        s.bodies = {"s5": (9e12, None), "s5:1": (9e12, None), "s50": (9e12, None)}
        st, b, wait = asyncio.run(s.refresh(5))
        self.assertEqual(st, 200)
        self.assertEqual(dc.calls[-1][1], {"force_refresh": "true"})
        self.assertNotIn("s5:1", s.bodies)
        self.assertIn("s50", s.bodies)  # another series untouched
        self.assertEqual(b is not None, True)
        self.assertEqual(len(s.infos[5][1]["eps"]), 2)
        n = len(dc.calls)
        st, _, wait = asyncio.run(s.refresh(5))  # again at once: no request
        self.assertEqual((st, len(dc.calls)), (429, n))
        self.assertGreater(wait, 0)
        st, _, _ = asyncio.run(s.refresh(6))  # another series within FORCE_ANY: no request either
        self.assertEqual((st, len(dc.calls)), (429, n))

    def test_dispatcharr_429_passed_on(self):
        s = mk(FakeDc(429))
        st, b, wait = asyncio.run(s.refresh(5))
        self.assertEqual((st, b, wait), (429, None, 30))


if __name__ == "__main__":
    unittest.main()
