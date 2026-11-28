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

from zapp import auth, db, devices, main, profiles, state
from zapp.settings import Settings

from test_auth import login_on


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
    KEYS = ("db", "settings", "auth", "devices", "stats", "shelves", "playback", "sync", "profiles")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = c
        st.settings = Settings(c)
        st.auth = self.a = auth.Auth(c, required=False)  # LOGIN=off; the login tests turn it on
        st.profiles = self.pr = profiles.Profiles(c)
        st.devices = devices.Devices(c, self.pr)
        st.stats = self.st = FakeStats(Path(self.tmp.name) / "zapp.db")
        self.sh_changed = []
        st.shelves = self.sh = SimpleNamespace(changed=lambda pid=None: self.sh_changed.append(pid))
        self.changed = []
        st.playback = SimpleNamespace(_changed=lambda: self.changed.append(1))
        st.sync = self.sy = FakeSync()
        self.c = TestClient(main.app)
        now = time.time()
        c.executemany("INSERT INTO favourites (channel_id, pos) VALUES (?, ?)", [(5, 0), (2, 1)])
        c.executemany("INSERT INTO watchlater (kind, id, added) VALUES (?, ?, ?)",
                      [("movie", 10, now - 5), ("series", 20, now)])
        c.execute("INSERT INTO liked (kind, id, added) VALUES ('movie', 11, ?)", (now,))
        c.execute("INSERT INTO resume (kind, item, sid, name, pos, dur, updated) "
                  "VALUES ('episode', 30, 20, 'S1E1', 100, 1000, ?)", (now - 100,))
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
        login_on(self.c, self.conn)
        self.conn.execute("INSERT INTO devices (name, hash, created) VALUES ('tv', 'deadbeefhash', 1)")
        self.conn.commit()
        r = self.export()
        self.assertIn("attachment", r.headers["content-disposition"])
        self.assertEqual(r.headers["cache-control"], "no-store")
        d = r.json()
        self.assertEqual((d["format"], d["version"]), ("zapp-state", state.VERSION))
        self.assertEqual(d["data"]["settings"], {"maxTiles": 2})
        self.assertEqual(len(d["data"]["profiles"]), 1)
        x = d["data"]["profiles"][0]
        self.assertEqual((x["name"], x["default"]), ("Default", True))
        self.assertEqual(x["favourites"], [5, 2])
        self.assertEqual([(w["kind"], w["id"]) for w in x["watchlater"]], [("series", 20), ("movie", 10)])
        self.assertEqual([w["id"] for w in x["liked"]], [11])
        self.assertEqual(x["resume"][0]["sid"], 20)
        self.assertEqual(x["layouts"]["server"]["order"], ["a"])
        txt = r.text
        a = main._inner.state.auth
        tok = self.c.cookies.get(auth.COOKIE)
        for bad in ("deadbeefhash", tok, *(m["hash"] for m in a.meta.values()), "alice", "sessions", "plays",
                    "devices"):
            self.assertNotIn(str(bad), txt)

    def test_roundtrip_replace_and_preview(self):
        d = self.export().json()
        self.conn.execute("DELETE FROM favourites")
        self.conn.execute("INSERT INTO favourites (channel_id, pos) VALUES (99, 0)")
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
        self.assertEqual(self.sh_changed, [None])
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
        good = {**self.export().json(), "version": 1}  # v1 shape: lists straight in data
        g2 = self.export().json()
        p0 = g2["data"]["profiles"][0]
        cases = [{**g2, "data": {"profiles": [{**p0, "name": ""}]}},
                 {**g2, "data": {"profiles": [p0, {**p0, "default": False}]}},  # same name twice
                 {**g2, "data": {"profiles": [p0, {**p0, "name": "B"}]}},  # two defaults
                 {**g2, "data": {"profiles": [{**p0, "color": "red"}]}},
                 {**g2, "data": {"profiles": [{**p0, "favourites": ["x"]}]}},
                 {**g2, "data": {"profiles": "x"}},
                 b"nope", b"[]", {"format": "other", "version": 1, "data": {}},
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
        d["data"]["profiles"][0]["favourites"] = [8, 9]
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

    def test_login_and_device_tokens(self):
        login_on(self.c, self.conn)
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

    # ---------- profiles (format v2) ----------
    def add(self, name, **kw):
        r = self.c.post("/api/profiles", json={"name": name, **kw})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["profile"]["id"]

    def test_export_active_or_all(self):
        b = self.add("Kids", color="#ff0000", emoji="K")
        self.conn.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (?, 'movie', 77, 1)", (b,))
        self.conn.execute("INSERT INTO meta VALUES (?, ?)", (f"p{b}/dashboard.layout.catalog",
                                                            json.dumps({"order": ["k"], "sizes": {}})))
        self.conn.commit()
        hb = {"X-Zapp-Profile": str(b)}
        one = self.c.get("/api/state/export", headers=hb).json()["data"]["profiles"]
        self.assertEqual([(p["name"], p["color"], p["emoji"], p["default"]) for p in one],
                         [("Kids", "#ff0000", "K", False)])
        self.assertEqual([w["id"] for w in one[0]["watchlater"]], [77])
        self.assertEqual(one[0]["layouts"]["catalog"]["order"], ["k"])
        self.assertEqual(one[0]["favourites"], [])
        allp = self.c.get("/api/state/export", params={"scope": "all"}).json()["data"]["profiles"]
        self.assertEqual([p["name"] for p in allp], ["Default", "Kids"])
        self.assertEqual([w["id"] for w in allp[0]["watchlater"]], [20, 10])
        self.assertEqual(self.c.get("/api/state/export", params={"scope": "x"}).status_code, 400)

    def test_import_into_chosen_profile(self):
        b = self.add("Kids")
        d = self.export().json()  # the Default profile's lists
        r = self.imp(d, "replace", dry=True)
        self.assertEqual(r.json()["profiles"], [{"name": "Default", "default": True, "counts": {
            "favourites": 2, "watchlater": 2, "liked": 1, "resume": 1, "layouts": 1}}])
        r = self.c.post("/api/state/import", params={"mode": "merge", "to": str(b)}, content=json.dumps(d))
        self.assertEqual(r.status_code, 200, r.text)
        q = lambda sql, *a: self.conn.execute(sql, a).fetchall()  # noqa: E731
        self.assertEqual(q("SELECT channel_id FROM favourites WHERE profile_id = ? ORDER BY pos", b), [(5,), (2,)])
        self.assertEqual(q("SELECT COUNT(*) FROM watchlater WHERE profile_id = ?", b), [(2,)])
        self.assertEqual(q("SELECT COUNT(*) FROM resume WHERE profile_id = ?", b), [(1,)])
        self.assertIsNotNone(q("SELECT 1 FROM meta WHERE key = ?", f"p{b}/dashboard.layout"))
        self.assertEqual(q("SELECT COUNT(*) FROM favourites WHERE profile_id = 1"), [(2,)])  # Default untouched
        self.assertEqual(self.sy.n, 0)  # not the synced profile: no Dispatcharr push
        # replace into b leaves the Default lists alone
        d["data"]["profiles"][0]["favourites"] = [9]
        self.c.post("/api/state/import", params={"mode": "replace", "to": str(b)}, content=json.dumps(d))
        self.assertEqual(q("SELECT channel_id FROM favourites WHERE profile_id = ?", b), [(9,)])
        self.assertEqual(q("SELECT channel_id FROM favourites WHERE profile_id = 1 ORDER BY pos"), [(5,), (2,)])
        self.assertEqual(self.c.post("/api/state/import", params={"to": "99"}, content=json.dumps(d)).status_code, 400)
        self.assertEqual(self.c.post("/api/state/import", params={"src": "3"}, content=json.dumps(d)).status_code, 400)

    def test_import_all_maps_by_name(self):
        b = self.add("Kids")
        self.conn.execute("INSERT INTO liked (profile_id, kind, id, added) VALUES (?, 'movie', 5, 1)", (b,))
        self.conn.commit()
        d = self.c.get("/api/state/export", params={"scope": "all"}).json()
        d["data"]["profiles"].append({"name": "Guest", "color": "#00ff00", "emoji": "", "favourites": [4],
                                      "watchlater": [], "liked": [], "resume": [], "layouts": {}})
        self.conn.execute("DELETE FROM liked")
        self.conn.commit()
        r = self.c.post("/api/state/import", params={"to": "all"}, content=json.dumps(d))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["counts"]["favourites"], 3)
        g = [i for i, p in self.pr.rows.items() if p["name"] == "Guest"]
        self.assertEqual(len(g), 1)  # created, in memory too
        q = lambda sql, *a: self.conn.execute(sql, a).fetchall()  # noqa: E731
        self.assertEqual(q("SELECT channel_id FROM favourites WHERE profile_id = ?", g[0]), [(4,)])
        self.assertEqual(q("SELECT id FROM liked WHERE profile_id = ?", b), [(5,)])
        self.assertEqual(q("SELECT id FROM liked WHERE profile_id = 1"), [(11,)])
        self.assertEqual(self.sy.n, 1)  # the Default profile changed: favourites pushed

    def test_v1_file_into_other_profile(self):
        b = self.add("Kids")
        v1 = {"format": "zapp-state", "version": 1, "data": {"favourites": [3], "settings": {"skipStep": 20}}}
        r = self.c.post("/api/state/import", params={"to": str(b)}, content=json.dumps(v1))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["profiles"][0]["name"], "Default")
        self.assertEqual(self.conn.execute("SELECT channel_id FROM favourites WHERE profile_id = ?",
                                           (b,)).fetchall(), [(3,)])
        self.assertEqual(self.conn.execute("SELECT value FROM settings WHERE key='skipStep'").fetchone()[0], "20")


class StateP1(Api):  # dev105 P1
    def test_rec_resume_export_import_roundtrip(self):
        now = time.time()
        self.conn.execute("INSERT INTO resume (kind, item, sid, name, pos, dur, updated) "
                          "VALUES ('rec', 77, NULL, 'News', 50, 3600, ?)", (now,))
        self.conn.commit()
        d = self.export().json()
        self.assertIn("rec", [r["kind"] for r in d["data"]["profiles"][0]["resume"]])
        self.conn.execute("DELETE FROM resume")
        self.conn.commit()
        r = self.imp(d, "replace")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.conn.execute("SELECT kind, item, pos FROM resume ORDER BY kind").fetchall(),
                         [("episode", 30, 100.0), ("rec", 77, 50.0)])
        bad = json.loads(json.dumps(d))
        bad["data"]["profiles"][0]["resume"].append({"kind": "rec", "id": 78, "pos": 5, "dur": -1})
        self.assertEqual(self.imp(bad).status_code, 400)  # rec rows validated like the others

    def test_prefs_and_reminders_roundtrip(self):
        self.pr.set_prefs(1, {"night": "subtle"})
        now = int(time.time())
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('rem.rows', ?)",
                          (json.dumps([[5, now + 3600, now + 7200, "Show", "Ch"]]),))
        self.conn.commit()
        d = self.export().json()
        x = d["data"]["profiles"][0]
        self.assertEqual(x["prefs"], {"night": "subtle"})
        self.assertEqual(x["reminders"][0][:3], [5, now + 3600, now + 7200])
        self.conn.execute("DELETE FROM meta WHERE key IN ('prefs', 'rem.rows')")
        self.conn.commit()
        self.pr.prefs.clear()
        r = self.imp(d, "merge")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.pr.prefs_of(1), {"night": "subtle"})
        rows = json.loads(self.conn.execute("SELECT value FROM meta WHERE key = 'rem.rows'").fetchone()[0])
        self.assertEqual(rows[0][0], 5)
        bad = json.loads(json.dumps(d))
        bad["data"]["profiles"][0]["prefs"] = {"night": "neon"}
        self.assertEqual(self.imp(bad).status_code, 400)

    def test_older_file_keeps_prefs_and_reminders(self):
        self.pr.set_prefs(1, {"night": "night"})
        now = int(time.time())
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('rem.rows', ?)",
                          (json.dumps([[5, now + 3600, now + 7200, "Show", "Ch"]]),))
        self.conn.commit()
        d = self.export().json()
        for k in ("prefs", "reminders"):
            d["data"]["profiles"][0].pop(k)
        d["zapp"] = "0.6-dev104"
        self.assertEqual(self.imp(d, "replace").status_code, 200)
        self.assertEqual(self.pr.prefs_of(1), {"night": "night"})
        self.assertIsNotNone(self.conn.execute("SELECT value FROM meta WHERE key = 'rem.rows'").fetchone())


if __name__ == "__main__":
    unittest.main()


class KidBackup(Api):
    """dev65: kid limits per profile + the household PIN (hash only, scope=all) in the backup file."""
    KEYS = Api.KEYS + ("kids",)

    def setUp(self):
        super().setUp()
        from zapp import kids
        self.kz = kids
        self.kd = main._inner.state.kids = kids.Kids(self.conn)

    def kid(self, name="Kids"):
        b = self.add(name)
        self.kd.set_cfg(b, {"groups": [3, 4], "mcap": "PG", "tcap": None})
        return b

    def test_export_kid_and_pin_hash_only(self):
        b = self.kid()
        h = self.kz.hash_pin("UDLR")
        self.kd._set(self.kz.K_PIN, h)
        self.kd._set(self.kz.K_SLOCK, "1")
        allf = self.c.get("/api/state/export", params={"scope": "all"})
        d = allf.json()["data"]
        self.assertEqual(d["profiles"][1]["kid"], {"groups": [3, 4], "mcap": "PG", "tcap": None})
        self.assertNotIn("kid", d["profiles"][0])
        self.assertEqual(d["kidpin"], {"hash": h, "slock": True})
        self.assertNotIn("UDLR", allf.text)
        self.assertEqual(self.c.get("/api/state/export", headers={"X-Zapp-Profile": str(b)}).status_code, 403)
        one = state.export(self.conn, [b])["data"]  # scope=active from an adult profile of this one
        self.assertNotIn("kidpin", one)  # one profile: no household PIN
        self.assertEqual(one["profiles"][0]["kid"]["mcap"], "PG")

    def test_import_kid_and_pin(self):
        b = self.kid()
        h = self.kz.hash_pin("LLRR")
        self.kd._set(self.kz.K_PIN, h)
        d = self.c.get("/api/state/export", params={"scope": "all"}).json()
        # a fresh Zapp: no kid profile, no PIN
        self.kd.set_cfg(b, None)
        self.kd._set(self.kz.K_PIN, None)
        self.kd.reload()
        pv = self.c.post("/api/state/import", params={"to": "all", "dry": "1"}, content=json.dumps(d)).json()
        self.assertEqual((pv["counts"].get("kid"), pv["counts"].get("pin")), (1, 1))
        r = self.c.post("/api/state/import", params={"to": "all"}, content=json.dumps(d))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.kd.is_kid(b))
        self.assertEqual(self.kd.allow[b], frozenset({3, 4}))
        self.assertEqual(self.kd.pin, h)
        self.assertTrue(self.kz.verify_pin("LLRR", self.kd.pin))

    def test_import_never_replaces_pin_or_unkids(self):
        b = self.kid()
        d = self.c.get("/api/state/export", params={"scope": "all"}).json()
        mine = self.kz.hash_pin("UUUU")
        self.kd._set(self.kz.K_PIN, mine)
        d["data"]["kidpin"] = {"hash": self.kz.hash_pin("DDDD"), "slock": True}
        del d["data"]["profiles"][1]["kid"]  # an older file without kid limits
        r = self.c.post("/api/state/import", params={"to": "all", "mode": "replace"}, content=json.dumps(d))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.kd.pin, mine)  # kept
        self.assertFalse(self.kd.slock)
        self.assertTrue(self.kd.is_kid(b))  # still a kid profile

    def test_pin_only_with_to_all_and_strict_hash(self):
        self.kid()
        d = self.c.get("/api/state/export", params={"scope": "all"}).json()
        d["data"]["kidpin"] = {"hash": self.kz.hash_pin("UDUD"), "slock": False}
        self.c.post("/api/state/import", params={"src": "0"}, content=json.dumps(d))  # to = active profile
        self.assertIsNone(self.kd.pin)
        # a huge scrypt cost is refused (would stall every PIN check)
        d["data"]["kidpin"] = {"hash": "scrypt$1073741824$8$1$" + "0" * 32 + "$" + "0" * 64, "slock": True}
        self.c.post("/api/state/import", params={"to": "all"}, content=json.dumps(d))
        self.assertIsNone(self.kd.pin)

    def test_bad_kid_and_default_never_kid(self):
        self.kid()
        d = self.c.get("/api/state/export", params={"scope": "all"}).json()
        d["data"]["profiles"][1]["kid"] = {"groups": "x"}
        self.assertEqual(self.c.post("/api/state/import", params={"to": "all"}, content=json.dumps(d)).status_code, 400)
        d["data"]["profiles"][1]["kid"] = {"groups": [1]}
        d["data"]["profiles"][0]["kid"] = {"groups": [1]}
        self.assertEqual(self.c.post("/api/state/import", params={"to": "all"}, content=json.dumps(d)).status_code, 200)
        self.assertFalse(self.kd.is_kid(1))
