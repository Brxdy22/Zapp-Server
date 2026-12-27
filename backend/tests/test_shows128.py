"""dev128: episodes of every Dispatcharr relation, not only the best one (provider-info without relation_id)."""
import asyncio
import sqlite3
import unittest
from unittest import mock

import httpx

from zapp.shows import Shows


def ep(i, s, n, ext="mkv"):
    return {"id": i, "uuid": f"u{i}", "season_number": s, "episode_number": n, "container_extension": ext}


TOP = {"name": "Show", "m3u_account": {"id": 1}, "episodes": {"1": [ep(11, 1, 1), ep(12, 1, 2)],
                                                               "2": [ep(21, 2, 1)]}}
REL = {7: {"m3u_account": {"id": 2}, "episodes": {"2": [ep(21, 2, 1, "mp4"), ep(22, 2, 2, "mp4")],
                                                  "0": [ep(91, 0, 1, "mp4")]}},
       8: {"m3u_account": {"id": 3}, "episodes": {"1": [ep(11, 1, 1), ep(99, 1, 2)], "2": [ep(23, 2, 3, "avi")]}}}


class FakeDc:
    def __init__(self):
        self.calls = []
        self.counts = []  # live episode_count reads
        self.live = 0  # what Dispatcharr counts now (None: the read fails)
        self.slow = 0.0  # provider-info delay; the refresh it stands for raises the count to 6

    async def get(self, path, params=None, **kw):
        if not path.endswith("/provider-info/"):
            self.counts.append(path)
            if self.live is None:
                raise httpx.ConnectTimeout("x")
            return httpx.Response(200, request=httpx.Request("GET", "http://d" + path),
                                  json={"episode_count": self.live})
        if self.slow and not (params or {}).get("relation_id"):
            await asyncio.sleep(self.slow)
            self.live = 6
        params = dict(params or {})
        self.calls.append((path, params))
        req = httpx.Request("GET", "http://d" + path)
        rel = params.get("relation_id")
        return httpx.Response(200, request=req, json=REL[rel] if rel else TOP)


class FakeTmdb:
    on = False


def mk(want):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, poster TEXT, tmdb_id INTEGER, eps INTEGER)")
    db.execute("INSERT INTO series VALUES (5, NULL, NULL, ?)", (want,))
    dc = FakeDc()
    s = Shows(dc, db, FakeTmdb(), None)
    asked = []

    async def rels(sid):
        asked.append(sid)
        return [{"account": 1, "name": "a", "rel": 6}, {"account": 2, "name": "b", "rel": 7},
                {"account": 3, "name": "c", "rel": 8}]
    seeded = {}
    s.rels = rels
    s.on_eplist = lambda sid, a, eps: seeded.__setitem__((sid, a), eps)
    return s, dc, asked, seeded


class Merge(unittest.TestCase):
    def test_merged_has_all_with_accounts(self):
        s, dc, asked, seeded = mk(6)
        info = asyncio.run(s._fetch(5))
        ids = [e["id"] for e in info["eps"]]
        self.assertEqual(ids, [11, 12, 21, 22, 23, 91])  # specials last; 99 = same S1 E2 as 12: not added
        self.assertEqual(len(dc.calls), 3)
        self.assertEqual({c[1].get("relation_id") for c in dc.calls[1:]}, {7, 8})
        for c in dc.calls[1:]:
            self.assertEqual(c[1]["refresh_interval"], dc.calls[0][1]["refresh_interval"])
        # play account: an account that really lists the episode; top account stays for shared ones
        self.assertEqual(s.eps[11]["account"], 1)
        self.assertEqual(s.eps[21]["account"], 1)
        self.assertEqual(s.eps[22]["account"], 2)
        self.assertEqual((s.eps[22]["ext"], s.eps[23]["ext"]), ("mp4", "avi"))
        self.assertEqual(s.eps[23]["account"], 3)
        self.assertEqual(s.eps[91]["account"], 2)
        self.assertEqual(s.eps[21]["accts"], [1, 2])
        self.assertEqual(s.eps[11]["accts"], [1, 3])
        self.assertEqual(s.eps[12]["accts"], [1])
        self.assertEqual(s.eps[23]["i"], 4)
        m, rel = asyncio.run(s.play_meta(22))
        self.assertEqual((rel["account"], rel["ext"]), (2, "mp4"))
        self.assertEqual(set(seeded), {(5, 1), (5, 2), (5, 3)})
        self.assertNotIn(22, seeded[(5, 1)])

    def test_no_extra_fetch_when_counts_match(self):
        s, dc, asked, seeded = mk(3)
        info = asyncio.run(s._fetch(5))
        self.assertEqual(len(info["eps"]), 3)
        self.assertEqual((len(dc.calls), asked), (1, []))
        self.assertEqual(s.eps[21]["account"], 1)

    def test_live_count_beats_old_index(self):
        s, dc, *_ = mk(3)
        dc.live = 6
        info = asyncio.run(s._fetch(5))
        self.assertIn(22, [e["id"] for e in info["eps"]])
        self.assertEqual(dc.counts, ["/api/vod/series/5/"])

    def test_live_count_failure_falls_back_to_index(self):
        s, dc, *_ = mk(3)
        dc.live = None
        self.assertEqual(len(asyncio.run(s._fetch(5))["eps"]), 3)
        s, dc, *_ = mk(6)
        dc.live = None
        self.assertEqual(len(asyncio.run(s._fetch(5))["eps"]), 6)

    def test_count_read_again_after_refresh(self):
        s, dc, *_ = mk(3)
        dc.live, dc.slow = 3, 0.05
        with mock.patch("zapp.shows.REFRESHED_S", 0.01):
            info = asyncio.run(s._fetch(5))
        self.assertEqual(len(info["eps"]), 6)

    def test_unknown_count_or_unwired(self):
        s, dc, asked, _ = mk(None)
        asyncio.run(s._fetch(5))
        self.assertEqual(len(dc.calls), 1)
        s, dc, asked, _ = mk(9)
        s.rels = None
        asyncio.run(s._fetch(5))
        self.assertEqual((len(dc.calls), dc.counts), (1, []))

    def test_failed_relation_keeps_top(self):
        s, dc, asked, _ = mk(9)

        async def bad(sid):
            raise RuntimeError("x")
        s.rels = bad
        info = asyncio.run(s._fetch(5))
        self.assertEqual(len(info["eps"]), 3)

    def test_force_passes_force_to_others(self):
        s, dc, *_ = mk(6)
        asyncio.run(s._fetch(5, force=True))
        self.assertTrue(all(c[1].get("force_refresh") == "true" for c in dc.calls))


class SourcesSeed(unittest.TestCase):
    def test_seed_answers_episode_ext(self):
        from zapp.sources import Sources
        src = Sources.__new__(Sources)
        src.eplists = {}
        src.dc = None  # would fail if fetched
        src.seed(5, 2, {22: "mp4"})
        self.assertEqual(asyncio.run(src._episode_ext(5, 2, 7, 22)), "mp4")
        self.assertIsNone(asyncio.run(src._episode_ext(5, 2, 7, 12)))


if __name__ == "__main__":
    unittest.main()
