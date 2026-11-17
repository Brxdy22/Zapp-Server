"""Watch history (dev48): merge Zapp plays + AerioTV progress + in-progress resume rows, per-episode dedupe,
tombstones (Remove / Clear) honoured by merged() users, replay brings a row back, AerioTV sync never revives,
paging, profiles. No network."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp.history import HIST_MIN, PAGE, History, build, share
from zapp.playback import Playback

NOW = time.time()


class FakeStats:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.dblock = threading.Lock()
        self.pieces = {}
        self.conn.executescript(
            "CREATE TABLE plays (id INTEGER PRIMARY KEY, kind TEXT, item TEXT, name TEXT, start REAL, stop REAL, "
            "secs REAL, sid INTEGER, profile_id INTEGER NOT NULL DEFAULT 1);"
            "CREATE TABLE movies (id INTEGER PRIMARY KEY, name TEXT, year INTEGER, poster TEXT, tmdb_id INTEGER, dur REAL);"
            "CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT, year INTEGER, poster TEXT, tmdb_id INTEGER);"
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);")
        self.conn.execute("INSERT INTO movies VALUES (101, 'Movie A', 2001, NULL, NULL, NULL)")
        self.conn.execute("INSERT INTO movies VALUES (102, 'Movie B', 2002, NULL, NULL, NULL)")
        self.conn.execute("INSERT INTO series VALUES (9, 'Show', 2010, NULL, NULL)")
        self.conn.commit()
        eps = {201: {"s": 3, "n": 18, "name": "Title", "sid": 9}}
        self.s = SimpleNamespace(shows=SimpleNamespace(eps=eps, infos={}), vod=SimpleNamespace(sources={}))


def play(st, kind, item, stop, secs, sid=None, name=None, pid=1):
    st.conn.execute("INSERT INTO plays (kind, item, name, start, stop, secs, sid, profile_id) VALUES (?,?,?,?,?,?,?,?)",
                    (kind, str(item), name, stop - secs, stop, secs, sid, pid))
    st.conn.commit()


class Pure(unittest.TestCase):
    def test_merge_and_dedupe(self):
        plays = [("movie", "101", NOW - 100, 4000, None, "Movie A"),
                 ("episode", "201", NOW - 50, 1500, 9, "Show · S3E18 · Title"),
                 ("movie", "103", NOW - 10, HIST_MIN - 1, None, "Peek")]  # too short
        aerio = [("movie", 101, None, None, None, 5990, 6000, NOW - 20, 1),  # same movie on AerioTV, newer
                 ("episode", 202, 9, 3, 19, 0, 0, NOW - 5, 0),  # placeholder: no watch
                 ("episode", 200, 9, 3, 17, 2390, 2400, NOW - 300, 1)]
        local = [("movie", 102, None, "Movie B", 1200, 6000, NOW - 1),  # playing now (in progress)
                 ("movie", 104, None, None, 0.0, 6000, NOW),  # mark unwatched: no row
                 ("movie", 105, None, None, 6000, 6000, NOW)]  # mark watched: no row
        keys = build(plays, aerio, local, {})
        self.assertEqual([(k[0], k[1]) for k in keys],
                         [("movie", 102), ("movie", 101), ("episode", 201), ("episode", 200)])
        self.assertEqual(keys[1][2], NOW - 20)  # latest time of the merged sources
        self.assertEqual(keys[2][3], 9)

    def test_tombstone_until_newer(self):
        plays = [("movie", "101", NOW - 100, 4000, None, None)]
        self.assertEqual(build(plays, [], [], {("movie", 101): NOW - 50}), [])
        self.assertEqual(len(build(plays, [], [], {("movie", 101): NOW - 200})), 1)  # played again since

    def test_share(self):
        self.assertEqual(share(None), 0)
        self.assertEqual(share(("movie", 1, None, None, 3000, 6000, 0, 0, None, None)), 0.5)
        self.assertEqual(share(("movie", 1, None, None, 1, 6000, 0, 1, None, None)), 1)


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = FakeStats(Path(self.tmp.name) / "z.db")
        self.pb = Playback(self.st)
        self.h = History(self.pb)
        play(self.st, "movie", 101, NOW - 1000, 3000, name="Movie A")
        play(self.st, "episode", 201, NOW - 500, 1500, sid=9, name="Show · S3E18 · Title")
        self.pb.set_aerio([("movie", 102, None, None, None, 5990.0, 6000.0, NOW - 100, 1)])

    def tearDown(self):
        self.st.conn.close()
        self.tmp.cleanup()

    def ids(self, pid=1):
        return [(r["kind"], r["id"]) for r in self.h.page(pid)["rows"]]

    def test_page(self):
        d = self.h.page()
        self.assertEqual((d["page"], d["pages"], d["total"]), (0, 1, 3))
        self.assertEqual(self.ids(), [("movie", 102), ("episode", 201), ("movie", 101)])
        ep = d["rows"][1]
        self.assertEqual((ep["sid"], ep["sub"], ep["name"]), (9, "S3E18 · Title", "Show"))
        self.assertEqual(d["rows"][0]["f"], 1)  # AerioTV finished
        self.assertEqual(d["rows"][0]["name"], "Movie B")

    def test_profiles(self):
        play(self.st, "movie", 101, NOW - 10, 600, pid=2)
        self.pb._changed()
        self.assertEqual(self.ids(2), [("movie", 101)])  # own plays, no AerioTV rows

    def test_remove_hides_everywhere_until_played_again(self):
        self.h.remove([("movie", 102)])
        self.assertNotIn(("movie", 102), self.ids())
        self.assertNotIn("102", json.loads(self.pb.played())["m"])  # merged() honours the tombstone
        # the AerioTV sync hands the same row again: stays hidden
        self.pb.set_aerio([("movie", 102, None, None, None, 5990.0, 6000.0, NOW - 100, 1)])
        self.assertNotIn(("movie", 102), self.ids())
        # played again on AerioTV (newer): back
        self.pb.set_aerio([("movie", 102, None, None, None, 300.0, 6000.0, time.time() + 1, 0)])
        self.assertIn(("movie", 102), self.ids())

    def test_replay_in_zapp_brings_back(self):
        self.h.remove([("movie", 101)])
        self.assertNotIn(("movie", 101), self.ids())
        time.sleep(0.01)
        self.pb.report("movie", 101, None, 900.0, 6000.0)
        self.assertEqual(self.ids()[0], ("movie", 101))

    def test_clock_ahead_still_hidden(self):
        self.pb.set_aerio([("movie", 102, None, None, None, 5990.0, 6000.0, time.time() + 3600, 1)])
        self.h.remove([("movie", 102)])
        self.assertNotIn(("movie", 102), self.ids())

    def test_mark_unwatched_keeps_row(self):
        self.pb.mark([("movie", 101, None)], False)
        rows = {(r["kind"], r["id"]): r for r in self.h.page()["rows"]}
        self.assertEqual(rows[("movie", 101)]["f"], 0)

    def test_clear(self):
        self.assertEqual(self.h.clear(), 3)
        self.assertEqual(self.h.page()["rows"], [])
        self.assertEqual(self.h.page(2)["total"], 0)

    def test_paging(self):
        for i in range(PAGE + 5):
            play(self.st, "movie", 1000 + i, NOW - 2000 - i, 120)
        self.pb._changed()
        d0, d1 = self.h.page(1, 0), self.h.page(1, 1)
        self.assertEqual((d0["pages"], len(d0["rows"]), len(d1["rows"])), (2, PAGE, 8))
        self.assertEqual(self.h.page(1, 99)["page"], 1)  # clamped
        self.assertFalse({r["id"] for r in d0["rows"]} & {r["id"] for r in d1["rows"]})

    def test_memo(self):
        a = self.h._keys(1)
        self.assertIs(self.h._keys(1), a)
        self.pb.report("movie", 101, None, 900.0, 6000.0)
        self.assertIsNot(self.h._keys(1), a)


class Api(unittest.TestCase):
    """Routes: validation, active profile, remove / clear answer."""
    KEYS = ("db", "settings", "auth", "profiles", "history")

    def setUp(self):
        from starlette.testclient import TestClient
        from zapp import auth, db, main, profiles
        from zapp.settings import Settings

        self.main = main
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = c
        st.settings = Settings(c)
        st.auth = auth.Auth(c, required=False)
        st.profiles = profiles.Profiles(c)
        self.fs = FakeStats(Path(self.tmp.name) / "h.db")
        self.pb = Playback(self.fs)
        st.history = self.h = History(self.pb)
        play(self.fs, "movie", 101, NOW - 100, 600)
        self.c = TestClient(main.app)

    def tearDown(self):
        for k in self.KEYS:
            if hasattr(self.main._inner.state, k):
                delattr(self.main._inner.state, k)
        self.fs.conn.close()
        self.conn.close()
        self.tmp.cleanup()

    def test_routes(self):
        r = self.c.get("/api/history?page=x")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["id"] for x in r.json()["rows"]], [101])
        self.assertEqual(r.headers["cache-control"], "no-store")
        for bad in ({}, {"items": []}, {"items": [{"kind": "live", "id": 1}]}, {"items": [{"kind": "movie", "id": -1}]},
                    {"items": [{"kind": "movie", "id": 1}] * 501}):
            self.assertEqual(self.c.post("/api/history/remove", json=bad).status_code, 400, bad)
        self.assertEqual(self.c.post("/api/history/remove", json={"items": [{"kind": "movie", "id": 101}]}).status_code, 204)
        self.assertEqual(self.c.get("/api/history").json()["total"], 0)
        self.assertEqual(self.c.post("/api/history/clear", json={}).status_code, 400)
        self.assertEqual(self.c.post("/api/history/clear", json={"all": True}).json(), {"n": 0})


if __name__ == "__main__":
    unittest.main()
