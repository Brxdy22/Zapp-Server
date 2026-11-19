"""Named channel collections (chancolls.py, dev59): store, per-profile isolation, kid limits, stale uuids kept,
limits, routes + refusals, backup round trip, v8 migration (idempotent, rollback-safe), profile delete. No network."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import chancolls, db, main, profiles, state
from zapp.chancolls import ChanColls, Refused
from zapp.hidden import Hidden
from zapp.kids import Kids

import test_profiles as tp

U = {i: f"0000000{i}-aaaa-bbbb-cccc-00000000000{i}" for i in range(1, 6)}
DATA = {"channels": [{"id": 1, "uuid": U[1], "group_id": 10, "name": "News 1", "number": 1},
                     {"id": 2, "uuid": U[2], "group_id": 10, "name": "News 2", "number": 2},
                     {"id": 3, "uuid": U[3], "group_id": 20, "name": "Toons", "number": 3}],
        "groups": [{"id": 10, "name": "News"}, {"id": 20, "name": "Kids"}]}


def uv(c):
    return c.execute("PRAGMA user_version").fetchone()[0]


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.cc = ChanColls(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_create_rename_order_delete(self):
        a = self.cc.create(1, "  Sports   Mix ")
        b = self.cc.create(1, "News")
        self.assertEqual([(c, n) for c, n, _ in self.cc.rows(1)], [(a, "Sports Mix"), (b, "News")])
        for bad in ("", "   ", "x" * 33, "a\x00b", 5, None):
            with self.assertRaises(Refused) as e:
                self.cc.create(1, bad)
            self.assertEqual(e.exception.status, 400)
        with self.assertRaises(Refused) as e:
            self.cc.create(1, "sports mix")  # duplicate, any case
        self.assertEqual((e.exception.status, e.exception.reason), (409, "exists"))
        self.assertEqual(self.cc.rename(1, b, "Headlines"), "Headlines")
        with self.assertRaises(Refused):
            self.cc.rename(1, b, "SPORTS MIX")
        self.assertEqual(self.cc.rename(1, b, "headlines"), "headlines")  # own name, other case: fine
        self.assertEqual(self.cc.order(1, [b, 99, b]), [b, a])
        self.assertEqual([c for c, _, _ in ChanColls(self.conn).rows(1)], [b, a])  # stored
        self.cc.add(1, a, U[1])
        self.cc.delete(1, a)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM chan_coll_items").fetchone()[0], 0)
        with self.assertRaises(Refused) as e:
            self.cc.delete(1, a)
        self.assertEqual(e.exception.status, 404)

    def test_per_profile(self):
        a = self.cc.create(1, "Fav")
        k = self.cc.create(2, "Fav")  # same name in another profile: fine
        self.cc.add(1, a, U[1])
        self.cc.add(2, k, U[3])
        self.assertEqual(self.cc.rows(1)[0][2], [U[1]])
        self.assertEqual(self.cc.rows(2)[0][2], [U[3]])
        with self.assertRaises(Refused):
            self.cc.add(2, 999, U[1])
        self.cc.delete(2, k)
        self.assertEqual(self.cc.rows(1)[0][2], [U[1]])

    def test_stale_uuid_kept_and_returns(self):
        a = self.cc.create(1, "Mix")
        for u in (U[3], U[1], U[4]):
            self.cc.add(1, a, u)
        allu = {c["uuid"] for c in DATA["channels"]}
        out = self.cc.listing(1, DATA, allu)
        self.assertEqual(out, [{"id": a, "name": "Mix", "uuids": [U[1], U[3]], "gone": 1}])  # guide order
        back = {**DATA, "channels": DATA["channels"] + [{"id": 9, "uuid": U[4], "group_id": 10, "name": "Back",
                                                          "number": 9}]}
        out = self.cc.listing(1, back, allu | {U[4]})
        self.assertEqual((out[0]["uuids"], out[0]["gone"]), ([U[1], U[3], U[4]], 0))
        self.cc.remove(1, a, U[4])  # a gone uuid can be removed too
        self.assertEqual(self.cc.rows(1)[0][2], [U[3], U[1]])

    def test_limits(self):
        for i in range(chancolls.MAX_COLLS):
            self.cc.create(1, f"C{i}")
        with self.assertRaises(Refused) as e:
            self.cc.create(1, "one more")
        self.assertEqual((e.exception.status, e.exception.reason), (409, "limit"))
        cid = self.cc.rows(1)[0][0]
        self.conn.executemany("INSERT INTO chan_coll_items (profile_id, coll_id, uuid, pos) VALUES (1, ?, ?, ?)",
                              [(cid, f"u{i}", i) for i in range(chancolls.MAX_ITEMS)])
        self.conn.commit()
        self.cc.reload()
        with self.assertRaises(Refused) as e:
            self.cc.add(1, cid, U[1])
        self.assertEqual(e.exception.reason, "full")
        self.cc.add(1, cid, "u3")  # already in: no-op, not refused

    def test_check_kid_and_hidden(self):
        h = Hidden(self.conn)
        h.kids = SimpleNamespace(allow={5: frozenset({20})})
        kid_view = h.view(DATA, 5)
        ok = lambda g: g in {20}  # noqa: E731
        chancolls.check(DATA, kid_view, U[3], ok)
        with self.assertRaises(Refused) as e:
            chancolls.check(DATA, kid_view, U[1], ok)
        self.assertEqual(e.exception.status, 403)
        with self.assertRaises(Refused) as e:
            chancolls.check(DATA, DATA, U[5], lambda g: True)
        self.assertEqual(e.exception.status, 404)
        h.set(1, "channel", 2, True, DATA["channels"])
        with self.assertRaises(Refused) as e:
            chancolls.check(DATA, h.view(DATA, 1), U[2], lambda g: True)  # hidden for this profile
        self.assertEqual(e.exception.status, 404)
        # a kid listing never widens access: a forbidden uuid in the table is filtered on read
        a = self.cc.create(5, "Mine")
        self.cc.add(5, a, U[1])
        self.cc.add(5, a, U[3])
        out = self.cc.listing(5, kid_view, {c["uuid"] for c in DATA["channels"]})
        self.assertEqual((out[0]["uuids"], out[0]["gone"]), ([U[3]], 0))

    def test_backup_round_trip(self):
        a = self.cc.create(1, "Mix")
        self.cc.add(1, a, U[2])
        self.cc.add(1, a, U[4])  # stale: kept in the file too
        self.cc.create(1, "Empty")
        out = state._profile_data(self.conn, 1)
        self.assertEqual(out["collections"], [{"name": "Mix", "uuids": [U[2], U[4]]}, {"name": "Empty", "uuids": []}])
        cl = chancolls.clean_colls(out["collections"])
        self.assertEqual(cl, out["collections"])
        self.assertIsNone(chancolls.clean_colls(None))
        for bad in ({}, [1], [{"name": ""}], [{"name": "a", "uuids": "x"}], [{"name": "a", "uuids": ["bad uuid"]}],
                    [{"name": f"c{i}"} for i in range(31)]):
            with self.assertRaises(ValueError):
                chancolls.clean_colls(bad)
        self.assertEqual(len(chancolls.clean_colls([{"name": "A"}, {"name": "a"}])), 1)  # dup names fold
        # merge into profile 3 twice: no duplicates; same name gets the new uuids
        chancolls.apply_colls(self.conn, 3, cl, False)
        chancolls.apply_colls(self.conn, 3, [{"name": "mix", "uuids": [U[1]]}], False)
        self.conn.commit()
        self.cc.reload()
        self.assertEqual([(n, us) for _, n, us in self.cc.rows(3)], [("Mix", [U[2], U[4], U[1]]), ("Empty", [])])
        chancolls.apply_colls(self.conn, 3, [{"name": "Only", "uuids": [U[3]]}], True)  # replace
        self.conn.commit()
        self.cc.reload()
        self.assertEqual([(n, us) for _, n, us in self.cc.rows(3)], [("Only", [U[3]])])
        self.assertEqual(self.cc.rows(1)[0][2], [U[2], U[4]])  # source profile untouched

    def test_state_parse_round_trip(self):
        a = self.cc.create(1, "Mix")
        self.cc.add(1, a, U[1])
        f = state.export(self.conn)
        import json
        p = state.parse(json.dumps(f).encode())
        self.assertEqual(p["profiles"][0]["data"]["collections"], [{"name": "Mix", "uuids": [U[1]]}])
        self.assertEqual(state.counts(p["profiles"][0]["data"])["collections"], 1)

    def test_profile_delete_cleans(self):
        profiles.Profiles(self.conn)  # makes the table
        self.conn.execute("INSERT INTO profiles (id, name, color, emoji, created) VALUES (7, 'X', '#000000', '', 0)")
        self.conn.commit()
        pid = 7
        c = self.cc.create(pid, "Mix")
        self.cc.add(pid, c, U[1])
        profiles.delete_rows(self.conn, pid)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM chan_colls WHERE profile_id = ?", (pid,)).fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM chan_coll_items WHERE profile_id = ?", (pid,)).fetchone()[0], 0)


class Migration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_v8_from_v7_idempotent_and_rollback_safe(self):
        self.assertGreaterEqual(db.VERSION, 8)
        c = sqlite3.connect(self.dir / "zapp.db")
        self.assertEqual(db.migrate(c, db.MIGRATIONS[:7]), 7)  # a dev58 DB
        c.execute("CREATE TABLE IF NOT EXISTS keepme (x)")
        c.execute("INSERT INTO keepme VALUES (1)")
        c.commit()
        self.assertEqual(db.migrate(c, db.MIGRATIONS[:8]), 8)
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"chan_colls", "chan_coll_items", "keepme"} <= have)
        c.execute("INSERT INTO chan_colls (profile_id, coll_id, name, pos) VALUES (1, 1, 'Mix', 0)")
        c.commit()
        db._m8_chancolls(c)  # run again: no error, data kept
        self.assertEqual(db.migrate(c, db.MIGRATIONS[:8]), 8)
        self.assertEqual(c.execute("SELECT name FROM chan_colls").fetchall(), [("Mix",)])
        # dev58 code (7 migrations) on the v8 DB: left alone, logs newer
        with self.assertLogs("zapp.db", "WARNING") as lg:
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:7]), 8)
        self.assertIn("newer", lg.output[0])
        self.assertEqual(uv(c), 8)
        c.close()

    def test_fresh_same_shape_as_module(self):
        c = db.connect(self.dir)
        m = sqlite3.connect(":memory:")
        for st in chancolls.SCHEMA:
            m.execute(st)
        for t in ("chan_colls", "chan_coll_items"):
            self.assertEqual(list(c.execute(f"PRAGMA table_info({t})")), list(m.execute(f"PRAGMA table_info({t})")), t)
        c.close()


class Routes(unittest.TestCase):
    KEYS = tp.Api.KEYS
    add = tp.Api.add

    def setUp(self):
        tp.Api.setUp(self)
        st = main._inner.state
        self.data = DATA

        async def get():
            return self.data

        st.channels = SimpleNamespace(get=get, data=DATA, find=lambda i: None)
        st.hidden = Hidden(self.conn)
        st.kids = st.hidden.kids = self.k = Kids(self.conn)
        st.chancolls = ChanColls(self.conn)
        self.kid = self.add("Kid")["id"]

    def tearDown(self):
        for x in ("channels", "hidden", "kids", "chancolls"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tp.Api.tearDown(self)

    def test_flow_and_refusals(self):
        c = self.c
        self.assertEqual(c.get("/api/chancolls").json()["colls"], [])
        r = c.post("/api/chancolls", json={"name": "Sport"})
        self.assertEqual(r.status_code, 201, r.text)
        a = r.json()["id"]
        self.assertEqual(c.post("/api/chancolls", json={"name": "sport"}).json()["reason"], "exists")
        self.assertEqual(c.post("/api/chancolls", json={"name": ""}).status_code, 400)
        self.assertEqual(c.post("/api/chancolls", content=b"nope").status_code, 400)
        self.assertEqual(c.put(f"/api/chancolls/{a}/ch/{U[2]}").status_code, 204)
        self.assertEqual(c.put(f"/api/chancolls/{a}/ch/{U[1]}").status_code, 204)
        self.assertEqual(c.put(f"/api/chancolls/{a}/ch/{U[5]}").status_code, 404)  # not listed
        self.assertEqual(c.put(f"/api/chancolls/99/ch/{U[1]}").status_code, 404)
        self.assertEqual(c.put(f"/api/chancolls/{a}/ch/bad%20uuid").status_code, 404)
        d = c.get("/api/chancolls").json()
        self.assertEqual(d["colls"], [{"id": a, "name": "Sport", "uuids": [U[1], U[2]], "gone": 0}])
        self.assertEqual(d["max"]["colls"], 30)
        self.assertEqual(c.get("/api/chancolls").headers["cache-control"], "no-store")
        self.assertEqual(c.patch(f"/api/chancolls/{a}", json={"name": "Sports"}).json()["name"], "Sports")
        b = c.post("/api/chancolls", json={"name": "B"}).json()["id"]
        self.assertEqual(c.put("/api/chancolls/order", json={"ids": [b, a]}).json()["ids"], [b, a])
        self.assertEqual(c.put("/api/chancolls/order", json={"ids": "x"}).status_code, 400)
        self.assertEqual(c.delete(f"/api/chancolls/{a}/ch/{U[2]}").status_code, 204)
        self.assertEqual(c.delete(f"/api/chancolls/{b}").status_code, 204)
        self.assertEqual(c.delete(f"/api/chancolls/{b}").status_code, 404)
        # another profile sees none of it
        h = {"X-Zapp-Profile": str(self.kid)}
        self.assertEqual(c.get("/api/chancolls", headers=h).json()["colls"], [])

    def test_kid_profile(self):
        r = self.c.put(f"/api/profiles/kid/{self.kid}", json={"kid": True, "groups": [20]})
        self.assertEqual(r.status_code, 200, r.text)
        h = {"X-Zapp-Profile": str(self.kid)}
        r = self.c.post("/api/chancolls", headers=h, json={"name": "Cartoons"})
        self.assertEqual(r.status_code, 201, r.text)  # a kid may keep its own collections
        a = r.json()["id"]
        self.assertEqual(self.c.put(f"/api/chancolls/{a}/ch/{U[3]}", headers=h).status_code, 204)
        r = self.c.put(f"/api/chancolls/{a}/ch/{U[1]}", headers=h)
        self.assertEqual((r.status_code, r.json()["reason"]), (403, "kid"))  # outside its groups
        # a forbidden uuid that got in (backup import) is never listed
        self.conn.execute("INSERT INTO chan_coll_items (profile_id, coll_id, uuid, pos) VALUES (?, ?, ?, 9)",
                          (self.kid, a, U[1]))
        self.conn.commit()
        main._inner.state.chancolls.reload()
        d = self.c.get("/api/chancolls", headers=h).json()
        self.assertEqual(d["colls"][0]["uuids"], [U[3]])


if __name__ == "__main__":
    unittest.main()
