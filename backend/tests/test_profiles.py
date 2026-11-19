"""Profiles: API (add / rename / recolour / delete, limits, default protected), active profile resolution
(header > cookie, device token wins), per-profile scoping of every list (watch later, liked, favourites, resume,
played marks, because seeds, play log, layouts), cache isolation, delete cascade, Dispatcharr sync stays on
profile 1. No network."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.testclient import TestClient

from zapp import auth, db, devices, main, profiles
from zapp.playback import Playback
from zapp.settings import Settings
from zapp.stats import Stats
from zapp.sync import FavSync, progress_of

from test_auth import login_on
from test_progress import ROWS, prog_value
from test_shelves import NOW, Base
from test_sync import FakeDC


class FakeStats:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.dblock = threading.Lock()
        self.pieces = {"use:2": (1, {}), "pb:2": (1, {}), "pb:all": (1, {}), "sys": (1, {})}


class FakeSync:
    def __init__(self, conn):
        self.real = FavSync(FakeDC(), conn, "off")
        self.n = 0
        self.rev = 0

    def local(self):
        return self.real.local()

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
        st.auth = auth.Auth(c, required=False)  # LOGIN=off; the login tests turn it on
        st.profiles = self.pr = profiles.Profiles(c)
        st.devices = self.dv = devices.Devices(c, self.pr)
        st.stats = self.st = FakeStats(Path(self.tmp.name) / "zapp.db")
        self.forgot = []
        st.shelves = SimpleNamespace(changed=lambda pid=None: self.forgot.append(pid))
        st.playback = SimpleNamespace(_changed=lambda: None)
        st.sync = self.sy = FakeSync(c)
        self.c = TestClient(main.app)

    def tearDown(self):
        for k in self.KEYS:
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.st.conn.close()
        self.conn.close()
        self.tmp.cleanup()

    def add(self, name, **kw):
        r = self.c.post("/api/profiles", json={"name": name, **kw})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["profile"]

    def test_list_default_only(self):
        d = self.c.get("/api/profiles").json()
        self.assertEqual([(p["id"], p["name"]) for p in d["profiles"]], [(1, "Default")])
        self.assertEqual((d["active"], d["chosen"], d["default"], d["device"]), (1, False, 1, False))
        self.assertEqual(self.c.get("/api/profiles").headers["cache-control"], "no-store")

    def test_add_rename_recolour_and_validation(self):
        p = self.add("  Kids  room ", color="#FF00aa", emoji="🦊")
        self.assertEqual((p["name"], p["color"], p["emoji"]), ("Kids room", "#ff00aa", "🦊"))
        for bad in ({"name": ""}, {"name": "x" * 25}, {"name": "A", "color": "red"}, {"name": "A", "emoji": "x" * 9},
                    {"name": 3}, []):
            self.assertEqual(self.c.post("/api/profiles", json=bad).status_code, 400, bad)
        self.assertEqual(self.c.post("/api/profiles", json={"name": "kids ROOM"}).status_code, 409)  # name taken
        r = self.c.put(f"/api/profiles/{p['id']}", json={"name": "Kids", "color": "#00ff00"})
        self.assertEqual(r.json()["profile"]["name"], "Kids")
        self.assertEqual(self.conn.execute("SELECT name, color, emoji FROM profiles WHERE id = ?",
                                           (p["id"],)).fetchone(), ("Kids", "#00ff00", "🦊"))
        self.assertEqual(self.c.put("/api/profiles/1", json={"name": "Kids"}).status_code, 409)
        self.assertEqual(self.c.put("/api/profiles/1", json={"name": "Me"}).json()["profile"]["name"], "Me")
        self.assertEqual(self.c.put("/api/profiles/99", json={"name": "Q"}).status_code, 404)
        for i in range(profiles.MAX - 2):
            self.add(f"P{i}")
        self.assertEqual(self.c.post("/api/profiles", json={"name": "One more"}).status_code, 409)
        self.assertEqual(len(profiles.Profiles(self.conn).rows), profiles.MAX)  # all stored

    def test_resolve_header_cookie(self):
        b = self.add("B")["id"]
        g = lambda **kw: self.c.get("/api/profiles", **kw).json()  # noqa: E731
        self.assertEqual((g(headers={"X-Zapp-Profile": str(b)})["active"]), b)
        self.assertTrue(g(headers={"X-Zapp-Profile": str(b)})["chosen"])
        self.assertEqual(g(headers={"Cookie": f"a=1; zapp_p={b}"})["active"], b)
        self.assertEqual(g(headers={"X-Zapp-Profile": "1", "Cookie": f"zapp_p={b}"})["active"], 1)  # header wins
        d = g(headers={"Cookie": "zapp_p=77"})
        self.assertEqual((d["active"], d["chosen"]), (1, False))  # unknown -> Default
        self.assertEqual(g(headers={"X-Zapp-Profile": "abc"})["active"], 1)
        self.assertEqual(self.pr.resolve({"headers": [(b"x-zapp-profile", b"99999999999999")]}), (1, False))

    def test_default_protected_and_unknown(self):
        self.assertEqual(self.c.delete("/api/profiles/1").status_code, 400)
        self.assertEqual(self.c.delete("/api/profiles/42").status_code, 404)
        self.assertIn(1, self.pr.rows)

    def test_delete_cascade(self):
        b = self.add("B")["id"]
        k = self.add("K")["id"]
        c = self.conn
        for pid in (1, b, k):
            c.execute("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (?, 5, 0)", (pid,))
            c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (?, 'movie', 1, 1)", (pid,))
            c.execute("INSERT INTO liked (profile_id, kind, id, added) VALUES (?, 'movie', 1, 1)", (pid,))
            c.execute("INSERT INTO resume (profile_id, kind, item, pos, dur, updated) VALUES (?, 'movie', 1, 5, 9, 1)",
                      (pid,))
            c.execute("INSERT INTO plays (kind, item, name, start, stop, secs, profile_id) "
                      "VALUES ('live', '5', 'x', 1, 2, 1, ?)", (pid,))
            c.execute("INSERT INTO meta VALUES (?, '{}')", (profiles.layout_prefix(pid) + "dashboard.layout",))
            c.execute("INSERT INTO hidden_channels (profile_id, channel_id) VALUES (?, 5)", (pid,))
            c.execute("INSERT INTO hidden_groups (profile_id, group_id) VALUES (?, 2)", (pid,))
        c.execute("INSERT INTO meta VALUES ('p1/x', '1')")  # never matched by p1x-style prefixes of other ids
        c.commit()
        tok = "t" * 43
        c.execute("INSERT INTO devices (name, hash, created, profile_id) VALUES ('tv', ?, 1, ?)", (devices._h(tok), b))
        c.commit()
        main._inner.state.devices = self.dv = devices.Devices(c, self.pr)
        r = self.c.delete(f"/api/profiles/{b}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"deleted": b, "rows": 8})
        for t in profiles.TABLES:
            got = sorted(x[0] for x in c.execute(f"SELECT profile_id FROM {t}"))
            self.assertEqual(got, [1, k], t)
        keys = sorted(x[0] for x in c.execute("SELECT key FROM meta WHERE key LIKE '%dashboard.layout'"))
        self.assertEqual(keys, ["dashboard.layout", f"p{k}/dashboard.layout"])
        self.assertIsNotNone(c.execute("SELECT 1 FROM meta WHERE key = 'p1/x'").fetchone())
        self.assertNotIn(b, self.pr.rows)
        self.assertIsNone(c.execute("SELECT 1 FROM profiles WHERE id = ?", (b,)).fetchone())
        self.assertEqual(c.execute("SELECT profile_id FROM devices").fetchall(), [(1,)])  # TV moved to Default
        did = self.dv.check(tok)
        self.assertEqual(self.dv.profile_of(did), 1)
        self.assertEqual(self.forgot, [b])
        self.assertEqual(set(self.st.pieces), {"sys"})  # per-profile Dashboard pieces dropped
        self.assertEqual(self.c.get("/api/profiles", headers={"Cookie": f"zapp_p={b}"}).json()["active"], 1)

    def test_device_token_profile(self):
        b = self.add("B")["id"]
        self.conn.execute("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (?, 8, 0)", (b,))
        self.conn.execute("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (1, 3, 0)")
        self.conn.commit()
        code, poll = self.dv.start()
        r = self.c.post("/api/device/pair/approve", json={"code": code, "name": "TV", "profile": 99})
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/api/device/pair/approve", json={"code": code, "name": "TV", "profile": b})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["device"]["profile"], b)
        did = r.json()["device"]["id"]
        tok = self.dv.poll(poll)[1]
        h = {"Authorization": f"Bearer {tok}"}
        # the token's profile wins over a header / cookie
        hx = {**h, "X-Zapp-Profile": "1", "Cookie": "zapp_p=1"}
        d = self.c.get("/api/profiles", headers=hx).json()
        self.assertEqual(([p["id"] for p in d["profiles"]], d["active"], d["device"]), ([1, b], b, True))  # dev50: full list
        self.assertEqual(self.c.get("/api/favourites", headers=hx).json(), [8])
        self.assertEqual(self.c.get("/api/favourites").json(), [3])
        me = self.c.get("/api/device/me", headers=h).json()
        self.assertEqual((me["profile"], me["profile_name"]), (b, "B"))
        self.assertEqual(self.c.post("/api/profiles", headers=h, json={"name": "X"}).status_code, 403)
        self.assertEqual(self.c.delete(f"/api/profiles/{b}", headers=h).status_code, 403)
        self.assertEqual(self.c.put(f"/api/devices/{did}", headers=h, json={"profile": 1}).status_code, 403)
        # Settings > Devices: move it back to Default
        self.assertEqual(self.c.get("/api/devices").json()["devices"][0]["profile"], b)
        self.assertEqual(self.c.put(f"/api/devices/{did}", json={"profile": 77}).status_code, 400)
        self.assertEqual(self.c.put("/api/devices/999", json={"profile": 1}).status_code, 404)
        r = self.c.put(f"/api/devices/{did}", json={"profile": 1})
        self.assertEqual(r.json()["device"]["profile"], 1)
        self.assertEqual(self.c.get("/api/favourites", headers=h).json(), [3])
        self.assertEqual(devices.Devices(self.conn, self.pr).profile_of(did), 1)  # stored

    def test_favourites_scoped_and_sync_default_only(self):
        b = self.add("B")["id"]
        hb = {"X-Zapp-Profile": str(b)}
        self.assertEqual(self.c.put("/api/favourites/4", headers=hb).status_code, 204)
        self.assertEqual(self.c.put("/api/favourites/6", headers=hb).status_code, 204)
        self.assertEqual(self.sy.n, 0)  # other profile: never pushed to Dispatcharr
        self.assertEqual(self.c.put("/api/favourites/9").status_code, 204)
        self.assertEqual(self.sy.n, 1)
        self.assertEqual(self.c.get("/api/favourites", headers=hb).json(), [4, 6])
        self.assertEqual(self.c.get("/api/favourites").json(), [9])
        self.c.delete("/api/favourites/4", headers=hb)
        self.c.delete("/api/favourites/9", headers=hb)  # not B's: no-op
        self.assertEqual(self.c.get("/api/favourites", headers=hb).json(), [6])
        self.assertEqual(self.c.get("/api/favourites").json(), [9])
        # sync writes replace profile 1's list only
        self.sy.real._set_local([1, 2])
        self.assertEqual(self.sy.real.local(), [1, 2])
        self.assertEqual(self.c.get("/api/favourites", headers=hb).json(), [6])

    def test_layouts_per_profile(self):
        b = self.add("B")["id"]
        hb = {"X-Zapp-Profile": str(b)}
        lay = {"order": ["x"], "sizes": {}}
        self.assertEqual(self.c.put("/api/dashboard/layout?tab=catalog", headers=hb, json=lay).status_code, 200)
        self.assertIsNone(self.c.get("/api/dashboard/layout?tab=catalog").json()["layout"])
        self.assertEqual(self.c.get("/api/dashboard/layout?tab=catalog", headers=hb).json()["layout"]["order"], ["x"])
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM meta WHERE key = ?",
                                               (f"p{b}/dashboard.layout.catalog",)).fetchone())

    def test_clear_actions_active_profile_only(self):
        b = self.add("B")["id"]
        c = self.st.conn
        for pid in (1, b):
            c.execute("INSERT INTO resume (profile_id, kind, item, pos, dur, updated) VALUES (?, 'movie', 1, 5, 9, 1)",
                      (pid,))
            c.execute("INSERT INTO plays (kind, item, name, start, stop, secs, profile_id) "
                      "VALUES ('live', '5', 'x', 1, 2, 1, ?)", (pid,))
        c.commit()
        st = main._inner.state
        st.shelves = SimpleNamespace(seeds={}, changed=lambda pid=None: None)
        hb = {"X-Zapp-Profile": str(b)}
        self.assertEqual(self.c.post("/api/settings/action/clear-continue", headers=hb).json(), {"rows": 1})
        self.assertEqual(self.c.post("/api/settings/action/clear-history", headers=hb).json(), {"rows": 1})
        self.assertEqual(c.execute("SELECT profile_id FROM resume").fetchall(), [(1,)])
        self.assertEqual(c.execute("SELECT profile_id FROM plays").fetchall(), [(1,)])

    def test_clear_actions_open_to_non_admin(self):
        """Clear continue / clear history: any signed-in user, still only the active profile; the rest admin only."""
        b = self.add("B")["id"]
        c = self.st.conn
        for pid in (1, b):
            c.execute("INSERT INTO resume (profile_id, kind, item, pos, dur, updated) VALUES (?, 'movie', 1, 5, 9, 1)",
                      (pid,))
            c.execute("INSERT INTO plays (kind, item, name, start, stop, secs, profile_id) "
                      "VALUES ('live', '5', 'x', 1, 2, 1, ?)", (pid,))
        c.commit()
        main._inner.state.shelves = SimpleNamespace(seeds={}, changed=lambda pid=None: None)
        login_on(self.c, self.conn, user="alice")  # level 1: not a Dispatcharr admin
        hb = {"X-Zapp-Profile": str(b)}
        self.assertEqual(self.c.post("/api/settings/action/clear-continue", headers=hb).json(), {"rows": 1})
        self.assertEqual(self.c.post("/api/settings/action/clear-history", headers=hb).json(), {"rows": 1})
        self.assertEqual(c.execute("SELECT profile_id FROM resume").fetchall(), [(1,)])
        self.assertEqual(c.execute("SELECT profile_id FROM plays").fetchall(), [(1,)])
        for name in ("reindex", "tmdb-refill", "clear-posters"):
            self.assertEqual(self.c.post(f"/api/settings/action/{name}").status_code, 403, name)

    def test_login_covers_profiles(self):
        login_on(self.c, self.conn)
        other = TestClient(main.app)
        self.assertEqual(other.get("/api/profiles").status_code, 401)
        self.assertEqual(other.post("/api/profiles", json={"name": "X"}).status_code, 401)
        self.assertEqual(self.c.get("/api/profiles").status_code, 200)


class Scoping(Base):
    """Shelves + Playback with two profiles: lists, caches and seeds never cross."""

    async def test_lists_and_cache_isolation(self):
        sh = self.sh
        self.assertTrue(sh.later_set("movie", 4, True, 1))
        self.assertTrue(sh.later_set("series", 10, True, 2))
        self.assertTrue(sh.liked_set("movie", 6, True, 2))
        ids1, ids2 = json.loads(sh.later_ids(1).raw), json.loads(sh.later_ids(2).raw)
        self.assertEqual((ids1, ids2), ({"movie": [4], "series": []}, {"movie": [], "series": [10]}))
        self.assertIs(sh.later_ids(2), sh.later_ids(2))  # cached per profile
        a = json.loads((await sh.body("later", 0, 0, 1)).raw)["items"]
        b = json.loads((await sh.body("later", 0, 0, 2)).raw)["items"]
        self.assertEqual(([x["id"] for x in a], [x["id"] for x in b]), ([4], [10]))
        self.assertEqual(json.loads((await sh.body("liked", 0, 0, 1)).raw)["items"], [])
        self.assertEqual([x["id"] for x in json.loads((await sh.body("liked", 0, 0, 2)).raw)["items"]], [6])
        # a change in profile 2 leaves profile 1's cached Body alone
        b1 = sh.later_ids(1)
        sh.later_set("movie", 5, True, 2)
        self.assertIs(sh.later_ids(1), b1)
        self.assertEqual(json.loads(sh.later_ids(2).raw)["movie"], [5])
        b = json.loads((await sh.body("later", 0, 0, 2)).raw)["items"]
        self.assertEqual([x["id"] for x in b], [5, 10])
        a = json.loads((await sh.body("later", 0, 0, 1)).raw)["items"]
        self.assertEqual([x["id"] for x in a], [4])
        # shared rows are one cache entry whatever the profile
        self.assertIs(await sh.body("new", 0, 0, 1), await sh.body("new", 0, 0, 2))
        sh.later_set("movie", 4, False, 2)  # not in 2's list: 1 keeps it
        self.assertEqual(json.loads(sh.later_ids(1).raw)["movie"], [4])

    async def test_because_seeds_per_profile(self):
        self.play("movie", 1, None, NOW - 100, 4000)  # profile 1
        self.st.conn.execute("INSERT INTO plays (kind, item, name, start, stop, secs, profile_id) "
                             "VALUES ('movie', '6', 'x', ?, ?, 4000, 2)", (NOW - 50, NOW + 3950))
        self.st.conn.commit()
        d1 = json.loads((await self.sh.body("because", 0, 0, 1)).raw)
        d2 = json.loads((await self.sh.body("because", 0, 0, 2)).raw)
        d3 = json.loads((await self.sh.body("because", 0, 0, 3)).raw)
        self.assertEqual((d1["seed"]["id"], d2["seed"]["id"], d3["seed"]), (1, 6, None))

    async def test_resume_and_played_per_profile_aerio_default_only(self):
        pb = self.pb
        pb.set_aerio(progress_of(prog_value(ROWS))[1])
        pb.report("movie", 4, None, 600.0, 6000.0, 2)
        self.assertEqual(pb.resume_of("movie", 4, 2), {"pos": 600, "dur": 6000})
        self.assertIsNone(pb.resume_of("movie", 4, 1))
        self.assertEqual(pb.resume_of("movie", 101, 1), {"pos": 1800, "dur": 6000})  # AerioTV row: Default
        self.assertIsNone(pb.resume_of("movie", 101, 2))
        p1, p2 = json.loads(pb.played(1)), json.loads(pb.played(2))
        self.assertIn("101", p1["m"])
        self.assertNotIn("4", p1["m"])
        self.assertEqual(list(p2["m"]), ["4"])
        self.assertEqual(p2["e"], {})
        self.assertIs(pb.played(2), pb.played(2))
        r1, r2 = pb._res(1), pb._res(2)
        self.assertNotIn(("movie", 4), [(c["kind"], c["id"]) for c in r1])
        self.assertEqual([(c["kind"], c["id"]) for c in r2], [("movie", 4)])
        pb.report("movie", 4, None, 700.0, 6000.0, 1)  # same title, other profile: its own row
        self.assertEqual(pb.resume_of("movie", 4, 2), {"pos": 600, "dur": 6000})
        self.assertEqual(pb.resume_of("movie", 4, 1), {"pos": 700, "dur": 6000})


class PlayLog(unittest.TestCase):
    """The sampler logs one row per profile that asked for the stream; usage numbers filter by profile."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        s = Stats.__new__(Stats)  # no sampler task / app state: the pieces under test only
        s.conn = sqlite3.connect(Path(self.tmp.name) / "zapp.db", check_same_thread=False)
        s.dblock = threading.Lock()
        s.open, s.owner, s.pieces, s.pruned, s.uuids = {}, {}, {}, time.time(), (-1.0, {})
        self.job = SimpleNamespace(alive=True, connected=True, name="News", started=time.time() - 100,
                                   last=time.time())
        s.s = SimpleNamespace(live=SimpleNamespace(jobs={"u1": self.job}), vod=SimpleNamespace(sources={}, seen={}),
                              channels=SimpleNamespace(fetched=1, data={"channels": [{"uuid": "u1", "id": 7}]}))
        self.s = s

    def tearDown(self):
        self.s.conn.close()
        self.conn.close()
        self.tmp.cleanup()

    def test_rows_per_profile_and_usage(self):
        s = self.s
        s.note("l:u1", 2)
        self.assertEqual(s._sample(), [])
        s.note("l:u1", 3)  # joined later: counted too
        s._sample()
        s.s.live.jobs.clear()
        ended = s._sample()
        self.assertEqual(len(ended), 1)
        self.assertNotIn("l:u1", s.owner)
        s.pieces = {"use:2": (1, {}), "pb:all": (1, {})}
        s._write(ended)
        self.assertEqual(sorted(s.conn.execute("SELECT profile_id, item FROM plays")), [(2, "7"), (3, "7")])
        self.assertEqual(s.pieces, {})
        self.assertEqual(s._usage(2)["all"]["plays"], 1)
        self.assertEqual(s._usage(1)["all"]["plays"], 0)
        self.assertEqual(s._usage("all")["all"]["plays"], 2)
        self.assertEqual(s._usage(3)["top_channels"][0]["id"], "7")
        self.assertEqual(len(s._usage(3)["recent"]), 1)

    def test_unnoted_stream_is_default(self):
        s = self.s
        s._sample()
        s.s.live.jobs.clear()
        s._write(s._sample())
        self.assertEqual(s.conn.execute("SELECT profile_id FROM plays").fetchall(), [(1,)])


class MetaWhitelist(unittest.TestCase):
    """Profiles.update builds its SQL SET from clean_meta keys: only name/color/emoji may ever get through."""

    def test_clean_meta_only_known_keys(self):
        evil = {"name": "A", "color": "#ABCDEF", "emoji": "x", "id": 9, "created": 0,
                "name = 'x', id": "y", "kid": 1, "1=1; DROP TABLE profiles; --": 1}
        self.assertEqual(set(profiles.clean_meta(evil, False)), {"name", "color", "emoji"})
        self.assertEqual(profiles.clean_meta({"id": 5, "x; --": 1}, True), {})
        self.assertEqual(profiles.clean_meta({"emoji": "e", "created": 1}, True), {"emoji": "e"})

    def test_update_ignores_unknown_keys(self):
        conn = sqlite3.connect(":memory:")
        p = profiles.Profiles(conn)
        row, err = p.add({"name": "Kid"})
        self.assertIsNone(err)
        pid = row["id"]
        out, err = p.update(pid, {"id": 99, "created": 0, "name = 'pwn', id": 1, "color": "#112233"})
        self.assertIsNone(err)
        self.assertEqual((out["id"], out["name"], out["color"]), (pid, "Kid", "#112233"))
        self.assertEqual(conn.execute("SELECT id, name FROM profiles ORDER BY id").fetchall(),
                         [(1, "Default"), (pid, "Kid")])
        self.assertEqual(p.update(pid, {"id": 1}), (dict(p.rows[pid]), None))  # nothing to set: no SQL


if __name__ == "__main__":
    unittest.main()
