"""State export / import (/api/state/*): contents, no secrets, validation, merge vs replace, atomic, PIN + device
token rules. Through main.app (real middleware); lifespan not run, state set by hand. No network."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.testclient import TestClient

from zapp import auth, db, devices, main, state
from zapp.settings import Settings


class FakeStats:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.dblock = threading.Lock()


class FakeSync:
    def __init__(self):
        self.rev = 0
        self.n = 0

    def changed(self):
        self.n += 1


class Api(unittest.TestCase):
    KEYS = ("db", "settings", "auth", "devices", "stats", "shelves", "playback", "sync")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = c
        st.settings = Settings(c)
        st.auth = self.a = auth.Auth(c)
        st.devices = devices.Devices(c)
        st.stats = self.st = FakeStats(Path(self.tmp.name) / "zapp.db")
        st.shelves = self.sh = SimpleNamespace(later_gen=0, later_body=1, liked_gen=0, liked_body=1, seeds=None)
        self.changed = []
        st.playback = SimpleNamespace(_changed=lambda: self.changed.append(1))
        st.sync = self.sy = FakeSync()
        self.c = TestClient(main.app)
        now = time.time()
        c.executemany("INSERT INTO favourites (channel_id, pos) VALUES (?, ?)", [(5, 0), (2, 1)])
        c.executemany("INSERT INTO watchlater VALUES (?, ?, ?)", [("movie", 10, now - 5), ("series", 20, now)])
        c.execute("INSERT INTO liked VALUES ('movie', 11, ?)", (now,))
        c.execute("INSERT INTO resume VALUES ('episode', 30, 20, 'S1E1', 100, 1000, ?)", (now - 100,))
        c.execute("INSERT INTO settings VALUES ('maxTiles', '2')")
        c.execute("INSERT INTO meta VALUES ('dashboard.layout', ?)", (json.dumps({"order": ["a"], "sizes": {}}),))
        c.execute("INSERT INTO plays (kind, item, name, start, stop, secs) VALUES ('live', '5', 'x', 1, 2, 1)")
        c.commit()

    def tearDown(self):
        for k in self.KEYS:
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.st.conn.close()
        self.conn.close()
        self.tmp.cleanup()

    def export(self, client=None):
        r = (client or self.c).get("/api/state/export")
        self.assertEqual(r.status_code, 200, r.text)
        return r

    def imp(self, d, mode="merge", dry=False, client=None):
        p = {"mode": mode}
        if dry:
            p["dry"] = "1"
        return (client or self.c).post("/api/state/import", params=p, content=json.dumps(d))

    def test_export_contents_no_secrets(self):
        self.assertEqual(self.c.post("/api/auth/pin", json={"pin": "1234"}).status_code, 200)
        self.conn.execute("INSERT INTO devices (name, hash, created) VALUES ('tv', 'deadbeefhash', 1)")
        self.conn.commit()
        r = self.export()
        self.assertIn("attachment", r.headers["content-disposition"])
        self.assertEqual(r.headers["cache-control"], "no-store")
        d = r.json()
        self.assertEqual((d["format"], d["version"]), ("zapp-state", state.VERSION))
        x = d["data"]
        self.assertEqual(x["favourites"], [5, 2])
        self.assertEqual([(w["kind"], w["id"]) for w in x["watchlater"]], [("series", 20), ("movie", 10)])
        self.assertEqual([w["id"] for w in x["liked"]], [11])
        self.assertEqual(x["resume"][0]["sid"], 20)
        self.assertEqual(x["settings"], {"maxTiles": 2})
        self.assertEqual(x["layouts"]["server"]["order"], ["a"])
        txt = r.text
        pin = self.conn.execute("SELECT value FROM meta WHERE key=?", (auth.PIN_KEY,)).fetchone()[0]
        secret = self.conn.execute("SELECT value FROM meta WHERE key=?", (auth.SECRET_KEY,)).fetchone()[0]
        for bad in ("deadbeefhash", secret, *(v for v in json.loads(pin).values() if isinstance(v, str) and len(v) > 8), "auth.", "plays", "devices"):
            self.assertNotIn(str(bad), txt)

    def test_roundtrip_replace_and_preview(self):
        d = self.export().json()
        self.conn.execute("DELETE FROM favourites")
        self.conn.execute("INSERT INTO favourites VALUES (99, 0)")
        self.conn.execute("DELETE FROM liked")
        self.conn.commit()
        p = self.imp(d, "replace", dry=True)
        self.assertEqual(p.status_code, 200, p.text)
        self.assertEqual(p.json()["counts"], {"favourites": 2, "watchlater": 2, "liked": 1, "resume": 1,
                                              "settings": 1, "layouts": 1})
        self.assertNotIn("applied", p.json())
        self.assertEqual((p.json()["version"], p.json()["mode"]), (state.VERSION, "replace"))
        self.assertEqual(self.conn.execute("SELECT channel_id FROM favourites").fetchall(), [(99,)])  # dry: nothing
        r = self.imp(d, "replace")
        self.assertTrue(r.json()["applied"])
        self.assertEqual(self.conn.execute("SELECT channel_id FROM favourites ORDER BY pos").fetchall(), [(5,), (2,)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM liked").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plays").fetchone()[0], 1)  # play log untouched
        self.assertEqual((self.sh.later_body, self.sh.liked_body), (None, None))
        self.assertEqual((self.changed, self.sy.n), ([1], 1))

    def test_merge(self):
        now = time.time()
        d = {"format": "zapp-state", "version": 1, "data": {
            "favourites": [2, 7, 7], "watchlater": [{"kind": "movie", "id": 10, "added": 1}],
            "liked": [{"kind": "series", "id": 40}],
            "resume": [{"kind": "episode", "id": 30, "sid": 20, "pos": 5, "dur": 1000, "updated": now - 1000},
                       {"kind": "movie", "id": 50, "pos": 60, "dur": 6000, "updated": now - 10}],
            "settings": {"maxTiles": 1, "nope": 3, "skipStep": 11}, "layouts": {"catalog": {"order": ["b"]}},
            "future": {"x": 1}}}
        r = self.imp(d)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["counts"]["settings"], 1)  # unknown / bad setting skipped
        self.assertEqual(self.conn.execute("SELECT channel_id FROM favourites ORDER BY pos").fetchall(),
                         [(5,), (2,), (7,)])  # existing kept in order, new at the end
        self.assertNotEqual(self.conn.execute("SELECT added FROM watchlater WHERE id=10").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM liked").fetchone()[0], 2)
        self.assertEqual(self.conn.execute("SELECT pos FROM resume WHERE item=30").fetchone()[0], 100)  # newer kept
        self.assertEqual(self.conn.execute("SELECT pos FROM resume WHERE item=50").fetchone()[0], 60)
        self.assertEqual(self.conn.execute("SELECT value FROM settings WHERE key='maxTiles'").fetchone()[0], "1")
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM meta WHERE key='dashboard.layout'").fetchone())
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM meta WHERE key='dashboard.layout.catalog'").fetchone())

    def test_validation(self):
        good = self.export().json()
        cases = [b"nope", b"[]", {"format": "other", "version": 1, "data": {}},
                 {**good, "version": state.VERSION + 1}, {**good, "version": "1"}, {**good, "data": []},
                 {**good, "data": {"favourites": ["x"]}}, {**good, "data": {"favourites": [-1]}},
                 {**good, "data": {"watchlater": [{"kind": "show", "id": 1}]}},
                 {**good, "data": {"resume": [{"kind": "movie", "id": 1, "pos": 9, "dur": 1}]}},
                 {**good, "data": {"favourites": list(range(1, state.MAX_ROWS + 2))}}]
        for bad in cases:
            body = bad if isinstance(bad, bytes) else json.dumps(bad)
            r = self.c.post("/api/state/import", content=body)
            self.assertEqual(r.status_code, 400, bad if isinstance(bad, bytes) else str(bad)[:80])
        self.assertEqual(self.imp(good, "wipe").status_code, 400)
        self.assertEqual(self.c.post("/api/state/import", content=b" " * (state.MAX_BODY + 1)).status_code, 413)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM favourites").fetchone()[0], 2)  # untouched

    def test_atomic(self):
        d = self.export().json()
        d["data"]["favourites"] = [8, 9]
        orig = state.apply

        def boom(conn, data, mode):
            data = {**data, "settings": {"maxTiles": object()}}  # json.dumps fails mid-transaction
            return orig(conn, data, mode)

        state.apply = boom
        try:
            with self.assertRaises(TypeError):
                self.imp(d, "replace")
        finally:
            state.apply = orig
        self.assertEqual(self.conn.execute("SELECT channel_id FROM favourites ORDER BY pos").fetchall(), [(5,), (2,)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM liked").fetchone()[0], 1)

    def test_pin_and_device_tokens(self):
        self.assertEqual(self.c.post("/api/auth/pin", json={"pin": "1234"}).status_code, 200)
        other = TestClient(main.app)
        self.assertEqual(other.get("/api/state/export").status_code, 401)
        self.assertEqual(other.post("/api/state/import", content=b"{}").status_code, 401)
        self.export()  # the browser with the session
        tok = "t" * 43
        self.conn.execute("INSERT INTO devices (name, hash, created) VALUES ('tv', ?, 1)", (devices._h(tok),))
        self.conn.commit()
        main._inner.state.devices = devices.Devices(self.conn)  # reload the in-memory token map
        h = {"Authorization": f"Bearer {tok}"}
        self.assertEqual(other.get("/api/state/export", headers=h).status_code, 403)
        self.assertEqual(other.post("/api/state/import", headers=h, content=b"{}").status_code, 403)


if __name__ == "__main__":
    unittest.main()
