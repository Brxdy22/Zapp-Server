"""AerioTV watch progress, read-only: parse, merge with Zapp positions, played
marks, Continue watching rows, FavSync hand-off. No network."""
import asyncio
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db, sync
from zapp.playback import Playback, merged, next_up, play_key, by_activity, RES_N, EPS_WAIT
from zapp.sync import FavSync, progress_of

from test_sync import FakeDC, PATH, value

NOW = int(time.time())


def prog_value(rows, favs=(1,), stamp="2026-11-10T00:00:00Z"):
    v = value(list(favs))
    v["categories"]["progress"] = {"updatedAt": stamp, "deviceId": "TV-2", "data": {"rows": rows}}
    return v


ROWS = [
    [101, "m", 1800, 6000, NOW - 10, 0, None, 0, 0, "A movie"],  # in progress
    [102, "m", 5990, 6000, NOW - 20, 1, None, 0, 0, "Done movie"],  # finished
    [201, "e", 1000, 2400, NOW - 30, 0, 9, 3, 18, "Show S3E18", "future"],  # in progress, extra position
    [200, "e", 2390, 2400, NOW - 40, 1, 9, 3, 17, "Show S3E17"],  # finished, older
    [202, "e", 0, 0, NOW - 50, 0, 9, 3, 19, "placeholder"],  # next-episode placeholder
    [300, "e", 0, 0, NOW - 60, 1, 8, 1, 1, "done, no position"],
    ["x", "m", 1, 2, 3, 0],  # bad id
    [103, "s", 1, 2, 3, 0],  # bad type
    [104, "m", 1],  # short
    [101, "m", 1, 2, 3, 0],  # duplicate
]


class Parse(unittest.TestCase):
    def test_rows(self):
        stamp, rows = progress_of(prog_value(ROWS))
        self.assertEqual(stamp, "2026-11-10T00:00:00Z")
        self.assertEqual([(r[0], r[1]) for r in rows],
                         [("movie", 101), ("movie", 102), ("episode", 201), ("episode", 200),
                          ("episode", 202), ("episode", 300)])
        self.assertEqual(rows[0], ("movie", 101, None, 0, 0, 1800.0, 6000.0, float(NOW - 10), 0))
        self.assertEqual(rows[2][2:5], (9, 3, 18))
        self.assertEqual(rows[1][8], 1)

    def test_absent_and_malformed(self):
        self.assertEqual(progress_of(None), ("", []))
        v = value([1])
        del v["categories"]["progress"]
        self.assertEqual(progress_of(v), ("", []))
        v["categories"]["progress"] = {"data": {"rows": []}}  # no updatedAt
        self.assertIsNone(progress_of(v))
        v["categories"]["progress"] = {"updatedAt": "x", "data": {"rows": "nope"}}
        self.assertIsNone(progress_of(v))

    def test_merge_newer_wins(self):
        local = [("movie", 101, None, "Zapp name", 100.0, 6000.0, float(NOW))]  # newer than AerioTV
        _, rows = progress_of(prog_value(ROWS))
        m = {(r[0], r[1]): r for r in merged(local, rows)}
        self.assertEqual(m[("movie", 101)][4], 100.0)
        self.assertEqual(m[("movie", 101)][3], "Zapp name")
        self.assertNotIn(("episode", 202), m)  # placeholder left out
        self.assertEqual(m[("episode", 300)][7], 1)
        local = [("movie", 101, None, "Zapp name", 100.0, 6000.0, float(NOW - 999))]  # older
        m = {(r[0], r[1]): r for r in merged(local, rows)}
        self.assertEqual(m[("movie", 101)][4], 1800.0)
        self.assertEqual(m[("movie", 101)][3], "Zapp name")  # name kept from the local row


class FakeStats:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.dblock = threading.Lock()
        self.pieces = {}
        eps = {201: {"s": 3, "n": 18, "name": "Title"}}
        self.s = SimpleNamespace(shows=SimpleNamespace(eps=eps, infos={}),
                                 vod=SimpleNamespace(sources={}))


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = FakeStats(Path(self.tmp.name) / "z.db")
        self.pb = Playback(self.st)
        self.pb.set_aerio(progress_of(prog_value(ROWS))[1])

    def tearDown(self):
        self.st.conn.close()
        self.tmp.cleanup()

    def test_played(self):
        d = json.loads(self.pb.played())
        self.assertEqual(d["m"]["101"][0], 0.3)
        self.assertEqual(d["m"]["102"][0], 1)
        self.assertEqual(d["e"]["201"], [round(1000 / 2400, 3), NOW - 30, 9, 1000])
        self.assertEqual(d["m"]["101"][2], 1800)  # resume spot (Resume buttons)
        self.assertEqual(d["m"]["102"][2], 0)  # finished: no Resume
        self.assertEqual(d["e"]["200"][0], 1)
        self.assertEqual(d["e"]["300"][0], 1)
        self.assertNotIn("202", d["e"])
        self.assertIs(self.pb.played(), self.pb.played())  # cached
        self.pb.report("movie", 102, None, 60.0, 6000.0)  # restarted here (newer), under RES_MIN
        self.assertNotIn("102", json.loads(self.pb.played())["m"])

    def test_report_overrides(self):
        self.pb.report("movie", 102, None, 600.0, 6000.0)
        d = json.loads(self.pb.played())
        self.assertEqual(d["m"]["102"][0], 0.1)
        self.assertEqual(d["m"]["102"][2], 600)
        self.assertEqual(self.pb.resume_of("movie", 102), {"pos": 600, "dur": 6000})

    def test_resume_of(self):
        self.assertEqual(self.pb.resume_of("movie", 101), {"pos": 1800, "dur": 6000})
        self.assertIsNone(self.pb.resume_of("movie", 102))  # finished
        self.assertEqual(self.pb.resume_of("episode", 201), {"pos": 1000, "dur": 2400})
        self.assertIsNone(self.pb.resume_of("movie", 999))

    def test_continue_rows(self):
        rows = self.pb._res()
        self.assertEqual([(c["kind"], c["id"]) for c in rows], [("movie", 101), ("episode", 201)])
        ep = rows[1]
        self.assertEqual((ep["sid"], ep["sub"]), (9, "S3E18 · Title"))

    def test_hide_until_played_again(self):
        self.st.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self.pb.hide("series", 9)
        self.assertEqual([(c["kind"], c["id"]) for c in self.pb._res()], [("movie", 101)])
        self.assertEqual(json.loads(self.pb.played())["e"]["201"][3], 1000)  # resume spot kept
        self.pb.hide("movie", 101, pid=2)  # other profile: own list
        self.assertEqual(len(self.pb._res()), 1)
        self.pb.hide("movie", 101)
        self.assertEqual(self.pb._res(), [])
        time.sleep(0.01)
        self.pb.report("movie", 101, None, 1900.0, 6000.0)  # played again: back
        self.assertEqual([(c["kind"], c["id"]) for c in self.pb._res()], [("movie", 101)])

    def test_mark_watched_unwatched(self):
        self.pb.mark([("movie", 101, None), ("episode", 201, 9)], True)
        d = json.loads(self.pb.played())
        self.assertEqual((d["m"]["101"][0], d["m"]["101"][2]), (1, 0))
        self.assertEqual(d["e"]["201"][0], 1)
        self.assertEqual(self.pb._res(), [])  # finished: out of Continue watching
        self.pb.mark([("movie", 102, None), ("episode", 200, 9), ("movie", 555, None)], False)
        d = json.loads(self.pb.played())
        self.assertNotIn("102", d["m"])  # AerioTV said finished; the newer local row wins
        self.assertNotIn("200", d["e"])
        self.assertNotIn("555", d["m"])
        self.pb.mark([("movie", 555, None)], True)  # never played, no duration known
        self.assertEqual(json.loads(self.pb.played())["m"]["555"][0], 1)
        self.assertIsNone(self.pb.resume_of("movie", 555))

    def test_replace_whole(self):
        self.pb.set_aerio([])
        self.assertEqual(json.loads(self.pb.played()), {"m": {}, "e": {}})
        self.assertEqual(self.pb._res(), [])


class Hand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_pull_hands_rows_once_never_puts(self):
        got = []

        async def on(rows):
            got.append(rows)

        self.conn.execute("INSERT INTO favourites (channel_id, pos) VALUES (1, 0)")
        self.conn.commit()
        dc = FakeDC({PATH: prog_value(ROWS)})
        s = FavSync(dc, self.conn, "on")
        s.on_progress = on
        st = asyncio.run(s.run())
        self.assertEqual(len(got), 1)
        self.assertEqual(len(got[0]), 6)
        self.assertEqual(st["prog"], 1)
        self.assertEqual(dc.puts, [])  # progress is read-only; favourites agree
        asyncio.run(s.run())
        self.assertEqual(len(got), 1)  # unchanged: not handed again
        dc.store[PATH] = prog_value(ROWS[:1], stamp="2026-11-11T00:00:00Z")
        st = asyncio.run(s.run())
        self.assertEqual((len(got), len(got[1]), st["prog"]), (2, 1, 2))

    def test_malformed_progress_keeps_local_and_favs_sync(self):
        got = []

        async def on(rows):
            got.append(rows)

        v = value([5])
        v["categories"]["progress"] = {"data": {}}
        dc = FakeDC({PATH: v})
        s = FavSync(dc, self.conn, "on")
        s.on_progress = on
        st = asyncio.run(s.run())
        self.assertEqual(got, [])
        self.assertEqual(st["state"], "ok")
        self.assertEqual(s.local(), [5])

    def test_apply_error_does_not_break_sync(self):
        async def on(rows):
            raise RuntimeError("boom")

        dc = FakeDC({PATH: prog_value(ROWS, favs=(7,))})
        s = FavSync(dc, self.conn, "on")
        s.on_progress = on
        st = asyncio.run(s.run())
        self.assertEqual((st["state"], st["prog"]), ("ok", 0))
        self.assertEqual(s.local(), [7])

    def test_newer_schema_skips_progress(self):
        got = []

        async def on(rows):
            got.append(rows)

        v = prog_value(ROWS)
        v["schemaVersion"] = 4
        s = FavSync(FakeDC({PATH: v}), self.conn, "on")
        s.on_progress = on
        asyncio.run(s.run())
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()


class NextUp(unittest.TestCase):
    def test_pure(self):
        order = [1, 2, 3, 4, 5]
        self.assertEqual(next_up(order, {1, 2}, 2), 3)
        self.assertEqual(next_up(order, {2, 3, 4}, 2), 5)  # finished ones after it are skipped
        self.assertIsNone(next_up(order, {5}, 5))  # last episode
        self.assertIsNone(next_up(order, {2}, 99))  # not in the list
        self.assertIsNone(next_up(order, {2, 3, 4, 5}, 2))


class NextUpRows(unittest.TestCase):
    setUp, tearDown = Store.setUp, Store.tearDown
    EPS = [{"id": 200, "s": 3, "n": 17, "name": "A", "dur": 2400}, {"id": 201, "s": 3, "n": 18, "name": "B", "dur": 2400},
           {"id": 203, "s": 3, "n": 19, "name": "C", "dur": 2500}, {"id": 900, "s": 0, "n": 1, "name": "Sp", "dur": 60}]

    def test_finished_latest_shows_next(self):
        self.st.s.shows.infos[9] = (0, {"name": "Show", "eps": self.EPS})
        self.pb.mark([("episode", 201, 9)], True)
        rows = self.pb._res()
        nx = [c for c in rows if c["kind"] == "episode"]
        self.assertEqual(len(nx), 1)
        self.assertEqual((nx[0]["id"], nx[0]["sid"], nx[0]["next"], nx[0]["pos"], nx[0]["dur"]), (203, 9, True, 0, 2500))
        self.assertEqual((nx[0]["name"], nx[0]["sub"]), ("Show", "S3E19 · C"))
        self.assertEqual(rows[0]["kind"], "episode")  # newest activity first (marked just now)
        # hidden series: no card until played again
        self.st.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self.pb.hide("series", 9)
        self.assertEqual([c["kind"] for c in self.pb._res()], ["movie"])
        # next one marked watched too: nothing left (specials never next up)
        time.sleep(0.01)
        self.pb.mark([("episode", 203, 9)], True)
        self.assertEqual([c["kind"] for c in self.pb._res()], ["movie"])

    def test_next_started_keeps_its_spot(self):
        self.st.s.shows.infos[9] = (0, {"name": "Show", "eps": self.EPS})
        self.pb.report("episode", 203, 9, 300.0, 2500.0)
        time.sleep(0.01)
        self.pb.mark([("episode", 201, 9)], True)  # an older one marked later: still next up = 203 at 300 s
        nx = [c for c in self.pb._res() if c["kind"] == "episode"]
        self.assertEqual((nx[0]["id"], nx[0]["pos"], nx[0]["dur"], nx[0]["next"]), (203, 300, 2500, False))

    def test_unknown_list_asks_for_it(self):
        self.pb.mark([("episode", 201, 9)], True)
        self.assertEqual([c["kind"] for c in self.pb._res()], ["movie"])
        self.assertIn(9, self.pb.need)


class TieBreak(unittest.TestCase):
    def test_play_key(self):
        eps = {201: {"s": 3, "n": 18}, 900: {"s": 0, "n": 1}}
        row = lambda kind, item, name=None, s=None, n=None, upd=1.0: (kind, item, 9, name, 0, 1, upd, 1, s, n)
        self.assertEqual(play_key(row("episode", 201), eps), (3, 18))  # episode list
        self.assertEqual(play_key(row("episode", 5, s=2, n=4), {}), (2, 4))  # AerioTV row
        self.assertEqual(play_key(row("episode", 6, "Show - S1E7 · Title"), None), (1, 7))  # name label
        self.assertEqual(play_key(row("episode", 900), eps), (-1, 1))  # special: lowest
        self.assertEqual(play_key(row("episode", 7), {}), (-1, 0))
        self.assertEqual(play_key(row("movie", 1), eps), (0, 0))

    def test_batch_mark_sorts_by_play_order(self):
        eps = {i: {"s": 1, "n": i} for i in range(1, 8)}
        rows = [("episode", i, 9, None, 1, 1, 100.0, 1, None, None) for i in (3, 7, 1, 5)] + [("movie", 50, None, "M", 5, 9, 101.0, 0, None, None)]
        self.assertEqual([r[1] for r in by_activity(rows, eps)], [50, 7, 5, 3, 1])

    def test_constants(self):
        self.assertLessEqual(EPS_WAIT, 0.5)
        self.assertGreaterEqual(RES_N, 12)


class PerKindCap(unittest.TestCase):
    setUp, tearDown = Store.setUp, Store.tearDown

    def test_movies_never_squeeze_series(self):
        for i in range(RES_N + 5):
            self.pb.report("episode", 3000 + i, 700 + i, 300.0, 2500.0)
        time.sleep(0.01)
        for i in range(RES_N + 5):
            self.pb.report("movie", 5000 + i, None, 300.0, 6000.0)
        rows = self.pb._res()
        self.assertEqual(sum(c["kind"] == "movie" for c in rows), RES_N)
        self.assertEqual(sum(c["kind"] == "episode" for c in rows), RES_N)
        self.assertEqual(rows[0]["kind"], "movie")  # still newest first

    def test_batch_mark_next_up_from_highest(self):
        eps = [{"id": 300 + n, "s": 1, "n": n, "name": f"E{n}", "dur": 2400} for n in range(1, 9)]
        self.st.s.shows.infos[77] = (0, {"name": "Show", "eps": eps})
        for e in eps:
            self.st.s.shows.eps[e["id"]] = {**e, "sid": 77}
        self.pb.mark([("episode", 300 + n, 77) for n in (4, 1, 6, 2, 5, 3)], True)  # one batch: same time
        nx = [c for c in self.pb._res() if c["kind"] == "episode"]
        self.assertEqual((nx[0]["id"], nx[0]["sub"]), (307, "S1E7 · E7"))


class EpsRetry(unittest.TestCase):
    setUp, tearDown = Store.setUp, Store.tearDown

    def test_missing_series_not_retried_within_10_min(self):
        calls = []

        class Shows:
            infos, eps = {}, {}

            async def _info(self, sid):
                calls.append(sid)
                raise RuntimeError("not in Dispatcharr")

        self.st.s.shows = Shows()

        async def go():
            self.pb.need.add(75372)
            self.assertTrue(self.pb._eps_kick())
            await self.pb.eps_task
            self.pb.need.add(75372)  # asked again by the next rebuild
            self.assertFalse(self.pb._eps_kick())  # tried < NEXT_RETRY ago: no new load, no wait

        asyncio.run(go())
        self.assertEqual(calls, [75372])
