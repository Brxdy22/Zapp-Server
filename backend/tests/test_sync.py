"""FavSync tests against a fake Dispatcharr (no network). Run:
python -m unittest discover -s backend/tests  (with backend/ on PYTHONPATH)"""
import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import httpx

from zapp import db, sync
from zapp.sync import FavSync, merge, user_key

KEY = "viewer.aeriotv"
PATH = f"{sync.BASE}{KEY}/"


def value(ids, version=3, **extra_cats):
    return {
        "schemaVersion": version, "deviceId": "TV-1", "platform": "android", "appVersion": "x",
        "updatedAt": "2026-11-01T00:00:00Z",
        "categories": {
            "favorites": {"updatedAt": "2026-11-01T00:00:00Z", "deviceId": "TV-1",
                          "data": {"ids": ids, "futureMember": [1, 2]}, "extra": {"k": "v"}},
            "progress": {"updatedAt": "2026-11-01T00:00:00Z", "deviceId": "TV-2", "data": {"rows": [[5, 6, 7]]}},
            **extra_cats,
        },
        "envelopeUnknown": {"keep": True},
    }


class FakeDC:
    def __init__(self, store=None, put_status=200):
        self.store = store  # {path: value}
        self.puts = []
        self.put_status = put_status

    async def get_json(self, path, **kw):
        assert path == "/api/accounts/users/me/"
        return {"username": "Viewer"}

    async def get(self, path, **kw):
        req = httpx.Request("GET", "http://x" + path)
        if self.store and path in self.store:
            return httpx.Response(200, json=self.store[path], request=req)
        return httpx.Response(404, json={"code": "key_not_found"}, request=req)

    async def put(self, path, content=None, **kw):
        req = httpx.Request("PUT", "http://x" + path)
        if self.put_status == 200:
            self.puts.append((path, json.loads(content)))
            self.store = {**(self.store or {}), path: json.loads(content)}
            return httpx.Response(200, json={}, request=req)
        return httpx.Response(self.put_status, json={"code": "x"}, request=req)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def mk(self, dc, mode="on"):
        return FavSync(dc, self.conn, mode)

    def set_local(self, ids):
        self.conn.execute("DELETE FROM favourites")
        self.conn.executemany("INSERT INTO favourites (channel_id, pos) VALUES (?, ?)",
                              [(c, i) for i, c in enumerate(ids)])
        self.conn.commit()


class Pure(unittest.TestCase):
    def test_user_key_vectors(self):
        self.assertEqual(user_key("Alex"), "alex.aeriotv")
        self.assertEqual(user_key("ADMIN"), "admin.aeriotv")
        self.assertEqual(user_key("john.doe-1_x"), "john.doe-1_x.aeriotv")
        self.assertEqual(user_key("a@b.com"), "a-40b.com.aeriotv")
        self.assertEqual(user_key("first+tag"), "first-2btag.aeriotv")
        self.assertEqual(user_key("_admin"), "u_admin.aeriotv")
        self.assertEqual(user_key("José"), "jos-c3-a9.aeriotv")
        self.assertEqual(user_key("a" * 60), "a" * 46 + ".aeriotv")
        self.assertIsNone(user_key(""))

    def test_merge(self):
        self.assertEqual(merge(None, [1, 2], [3, 1]), [3, 1, 2])  # first sync: union
        self.assertEqual(merge([1, 2], [1], [1, 2]), [1])  # local removal
        self.assertEqual(merge([1, 2], [1, 2], [2]), [2])  # remote removal
        self.assertEqual(merge([1], [1, 4], [1, 5]), [1, 5, 4])  # both add
        self.assertEqual(merge([1, 2], [2, 4], [1, 2, 5]), [2, 5, 4])  # mixed
        self.assertEqual(merge([], [], [9, 8]), [9, 8])  # remote order kept

    def test_check(self):
        self.assertIsNone(sync.check(value([1])))
        self.assertIn("newer", sync.check(value([1], version=4)))
        self.assertIsNotNone(sync.check(value([1], version=2)))
        self.assertEqual(sync.check({"categories": {}}), "malformed")
        self.assertEqual(sync.check([]), "malformed")


class Flow(Base):
    def run_(self, coro):
        return asyncio.run(coro)

    def test_first_sync_union_and_roundtrip(self):
        self.set_local([10, 20])
        orig = value([30, 10])
        dc = FakeDC({PATH: json.loads(json.dumps(orig))})
        s = self.mk(dc)
        st = self.run_(s.run())
        self.assertEqual(st["state"], "ok")
        self.assertEqual(s.local(), [30, 10, 20])
        self.assertEqual(len(dc.puts), 1)
        sent = dc.puts[0][1]
        fav = sent["categories"]["favorites"]
        self.assertEqual(fav["data"]["ids"], [30, 10, 20])
        self.assertEqual(fav["data"]["futureMember"], [1, 2])  # unknown data member kept
        self.assertEqual(fav["extra"], {"k": "v"})
        self.assertEqual(fav["deviceId"], s.device_id)
        self.assertEqual(sent["platform"], "web")
        self.assertEqual(sent["schemaVersion"], 3)
        # every other category and unknown envelope field untouched
        self.assertEqual(sent["categories"]["progress"], orig["categories"]["progress"])
        self.assertEqual(sent["envelopeUnknown"], {"keep": True})
        self.assertEqual(set(sent["categories"]), set(orig["categories"]))
        self.assertEqual(s.base(), [30, 10, 20])

    def test_no_put_when_equal(self):
        self.set_local([1, 2])
        dc = FakeDC({PATH: value([1, 2])})
        s = self.mk(dc)
        self.run_(s.run())
        self.assertEqual(dc.puts, [])
        self.assertEqual(s.base(), [1, 2])

    def test_remote_removal_applies_locally(self):
        dc = FakeDC({PATH: value([1, 2])})
        s = self.mk(dc)
        self.run_(s.run())
        dc.store[PATH] = value([2])  # TV removed 1
        rev = s.rev
        self.run_(s.run())
        self.assertEqual(s.local(), [2])
        self.assertGreater(s.rev, rev)
        self.assertEqual(dc.puts, [])

    def test_local_removal_pushes(self):
        dc = FakeDC({PATH: value([1, 2])})
        s = self.mk(dc)
        self.run_(s.run())
        self.set_local([2])
        self.run_(s.run(push=True))
        self.assertEqual(dc.puts[-1][1]["categories"]["favorites"]["data"]["ids"], [2])

    def test_newer_schema_never_written(self):
        self.set_local([5])
        dc = FakeDC({PATH: value([1], version=4)})
        s = self.mk(dc)
        st = self.run_(s.run(push=True))
        self.assertEqual(st["state"], "skipped")
        self.assertEqual(dc.puts, [])
        self.assertEqual(s.local(), [5])  # not applied either

    def test_read_mode_never_puts(self):
        self.set_local([5])
        dc = FakeDC({PATH: value([1])})
        s = self.mk(dc, mode="read")
        st = self.run_(s.run(push=True))
        self.assertEqual(st["state"], "readonly")
        self.assertEqual(dc.puts, [])
        self.assertEqual(s.local(), [1, 5])

    def test_env_mode_alias_precedence(self):
        from unittest import mock
        dc = FakeDC({})
        cases = [({}, "on"), ({"AERIO_SYNC": "read"}, "read"), ({"DISPATCHARR_SYNC": "OFF"}, "off"),
                 ({"DISPATCHARR_SYNC": "read", "AERIO_SYNC": "off"}, "read")]  # new name wins over old alias
        for env, want in cases:
            with mock.patch.dict("os.environ", env, clear=False):
                for k in ("DISPATCHARR_SYNC", "AERIO_SYNC"):
                    if k not in env:
                        os.environ.pop(k, None)
                self.assertEqual(FavSync(dc, self.conn).mode, want, env)
        with mock.patch.dict("os.environ", {"DISPATCHARR_SYNC": "off", "AERIO_SYNC": "off"}):
            self.assertEqual(FavSync(dc, self.conn, "on").mode, "on")  # explicit arg beats both

    def test_legacy_key_read_only(self):
        self.set_local([5])
        dc = FakeDC({f"{sync.BASE}{sync.LEGACY_KEY}/": value([1])})
        s = self.mk(dc)
        st = self.run_(s.run(push=True))
        self.assertEqual(st["state"], "readonly")
        self.assertEqual(dc.puts, [])
        self.assertEqual(s.local(), [1, 5])

    def test_no_key_creates_it(self):
        self.set_local([7])
        dc = FakeDC({})
        s = self.mk(dc)
        self.run_(s.run(push=True))
        self.assertEqual(dc.puts[0][0], PATH)
        self.assertEqual(dc.puts[0][1]["categories"]["favorites"]["data"]["ids"], [7])

    def test_put_refused_keeps_pending(self):
        self.set_local([7])
        dc = FakeDC({PATH: value([1])}, put_status=413)
        s = self.mk(dc)
        st = self.run_(s.run(push=True))
        self.assertEqual(st["state"], "error")
        self.assertTrue(st["pending"])
        self.assertIsNone(s.base())

    def test_debounce_one_put(self):
        self.set_local([1])
        dc = FakeDC({PATH: value([1])})
        sync.DEBOUNCE = 0.05

        async def go():
            s = self.mk(dc)
            await s.run()
            for c in (2, 3, 4):
                self.conn.execute("INSERT INTO favourites (channel_id, pos) VALUES (?, ?)", (c, c))
                s.changed()
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.2)
            return s

        s = self.run_(go())
        self.assertEqual(len(dc.puts), 1)
        self.assertEqual(dc.puts[0][1]["categories"]["favorites"]["data"]["ids"], [1, 2, 3, 4])
        self.assertFalse(s.dirty)

    def test_toggle_during_put_is_pushed(self):
        self.set_local([1])
        dc = FakeDC({PATH: value([1])})
        sync.DEBOUNCE = 0.05
        real_put = dc.put

        async def go():
            s = self.mk(dc)
            await s.run()

            async def slow_put(path, **kw):
                if len(dc.puts) == 0:  # first PUT: user stars 3 while it is in flight
                    self.conn.execute("INSERT INTO favourites (channel_id, pos) VALUES (3, 3)")
                    s.changed()
                return await real_put(path, **kw)

            dc.put = slow_put
            self.conn.execute("INSERT INTO favourites (channel_id, pos) VALUES (2, 2)")
            s.changed()
            await asyncio.sleep(0.4)
            return s

        s = self.run_(go())
        self.assertEqual(len(dc.puts), 2)
        self.assertEqual(dc.puts[-1][1]["categories"]["favorites"]["data"]["ids"], [1, 2, 3])
        self.assertFalse(s.dirty)

    def test_timestamp_after_remote_and_backup_once(self):
        self.set_local([7])
        v = value([1])
        v["updatedAt"] = "2099-01-01T00:00:00Z"  # device clock ahead of ours
        dc = FakeDC({PATH: v})
        bdir = Path(self.tmp.name) / "backups"
        s = FavSync(dc, self.conn, "on", backup_dir=bdir)
        self.run_(s.run(push=True))
        sent = dc.puts[0][1]
        self.assertEqual(sent["updatedAt"], "2099-01-01T00:00:01Z")
        self.assertEqual(sent["categories"]["favorites"]["updatedAt"], "2099-01-01T00:00:01Z")
        files = list(bdir.iterdir())
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text()), v)  # the untouched value
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        self.set_local([7, 8])
        self.run_(s.run(push=True))
        self.assertEqual(len(dc.puts), 2)
        self.assertEqual(len(list(bdir.iterdir())), 1)  # only before the first write

    def test_unknown_ids_kept(self):
        # 999 is not a Zapp channel: it stays in the list both ways
        dc = FakeDC({PATH: value([999, 1])})
        s = self.mk(dc)
        self.run_(s.run())
        self.assertEqual(s.local(), [999, 1])

    def test_db_migration_adds_pos(self):
        tmp = tempfile.TemporaryDirectory()
        c = sqlite3.connect(Path(tmp.name) / "zapp.db")
        c.execute("CREATE TABLE favourites (channel_id INTEGER PRIMARY KEY)")
        c.executemany("INSERT INTO favourites VALUES (?)", [(3,), (1,)])
        c.commit()
        c.close()
        c = db.connect(Path(tmp.name))
        s = FavSync(FakeDC(), c, "off")
        self.assertEqual(s.local(), [1, 3])
        c.close()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()


class WipeGuard(Base):
    def run_(self, coro):
        return asyncio.run(coro)

    def test_lost_mirror_keeps_and_restores(self):
        dc = FakeDC({PATH: value([1, 2, 3, 4])})
        s = self.mk(dc)
        self.run_(s.run())
        dc.store = {}  # value gone (404 on both keys)
        self.run_(s.run())
        self.assertEqual(s.local(), [1, 2, 3, 4])
        self.assertEqual(dc.puts[-1][1]["categories"]["favorites"]["data"]["ids"], [1, 2, 3, 4])

    def test_malformed_favourites_kept(self):
        dc = FakeDC({PATH: value([1, 2, 3])})
        s = self.mk(dc)
        self.run_(s.run())
        v = value([1])
        v["categories"]["favorites"]["data"] = "junk"
        dc.store[PATH] = v
        self.run_(s.run())
        self.assertEqual(s.local(), [1, 2, 3])

    def test_explicit_empty_held_many(self):
        dc = FakeDC({PATH: value([1, 2, 3])})
        s = self.mk(dc)
        self.run_(s.run())
        dc.store[PATH] = value([])
        self.run_(s.run())
        self.assertEqual(s.local(), [1, 2, 3])
        self.assertEqual(dc.puts, [])  # nothing written over it either

    def test_explicit_empty_few_applies(self):
        dc = FakeDC({PATH: value([5])})
        s = self.mk(dc)
        self.run_(s.run())
        dc.store[PATH] = value([])  # last favourite removed on the TV
        self.run_(s.run())
        self.assertEqual(s.local(), [])

    def test_pure(self):
        self.assertEqual(sync.remote_view(None, [1]), ([], None, False))
        self.assertEqual(sync.remote_view(value([]), [1, 2, 3]), ([], [1, 2, 3], True))
        self.assertEqual(sync.remote_view(value([2]), [1, 2, 3]), ([2], [1, 2, 3], False))
        self.assertEqual(sync.remote_view(None, []), ([], [], False))

    def test_lost_mirror_keeps_progress(self):
        got = []
        dc = FakeDC({PATH: value([1])})
        s = self.mk(dc)

        async def on(rows):
            got.append(len(rows))

        s.on_progress = on
        self.run_(s.run())
        dc.store = {}
        self.run_(s.run())
        self.assertEqual(len(got), 1)  # the second (lost) pull handed nothing on


def rvalue(ids, rows, **kw):
    v = value(ids, **kw)
    v["categories"]["reminders"] = {"updatedAt": "2026-11-01T00:00:00Z", "deviceId": "TV-1",
                                    "data": {"rows": rows, "other": 1}}
    return v


FUT = 4_000_000_000  # far future (Unix s)


class Reminders(Base):
    """dev65 reminders two-way (spec 4.4)."""

    def run_(self, coro):
        return asyncio.run(coro)

    def test_pure(self):
        self.assertEqual(sync.rem_row([1, FUT, FUT + 60, "T" * 80, "N"]), [1, FUT, FUT + 60, "T" * 60, "N"])
        self.assertEqual(sync.rem_row([1, FUT, FUT + 60, "é" * 40, "x"])[3], "é" * 30)  # 60 bytes, char boundary
        self.assertIsNone(sync.rem_row([1, FUT + 60, FUT, "", ""]))  # end before start
        self.assertIsNone(sync.rem_row([True, FUT, FUT + 1]))
        self.assertIsNone(sync.rem_row([1, 10, 20, "", ""], now=100))  # over
        self.assertEqual(sync.rem_row([1, FUT, FUT + 1]), [1, FUT, FUT + 1, "", ""])
        a, b, c = [1, FUT, FUT + 9, "a", "x"], [2, FUT, FUT + 9, "b", "y"], [3, FUT + 5, FUT + 9, "c", "z"]
        self.assertEqual(sync.merge_rems(None, [a], [b], 0), [a, b])  # first sync: union
        self.assertEqual(sync.merge_rems(["1:%d" % FUT, "2:%d" % FUT], [a], [a, b], 0), [a])  # local removal
        self.assertEqual(sync.merge_rems(["1:%d" % FUT, "2:%d" % FUT], [a, b], [b], 0), [b])  # remote removal
        self.assertEqual(sync.merge_rems(["1:%d" % FUT], [a, c], [a, b], 0), [a, b, c])  # both add
        self.assertEqual(sync.rems_of({"categories": {"reminders": {"data": "x"}}}), None)
        self.assertEqual(sync.rems_of({"categories": {}}), ([], False))

    def test_pull_then_local_add_pushes_only_reminders(self):
        self.set_local([1])
        row = [7, FUT, FUT + 1800, "Show", "Chan"]
        dc = FakeDC({PATH: rvalue([1], [row, [8, 100, 200, "old", "gone"]])})  # a past row: dropped, no write for it
        s = self.mk(dc)
        st = self.run_(s.run())
        self.assertEqual(s.rems(), [row])
        self.assertEqual(st["rem"], 1)
        self.assertEqual(dc.puts, [])
        new = [9, FUT + 3600, FUT + 5400, "Film", "Other"]
        s.edit_rems([new])
        self.run_(s.run(push=True))
        sent = dc.puts[-1][1]["categories"]
        self.assertEqual(sent["reminders"]["data"]["rows"], [row, new])
        self.assertEqual(sent["reminders"]["data"]["other"], 1)  # unknown member kept
        self.assertEqual(sent["reminders"]["deviceId"], s.device_id)
        self.assertEqual(sent["favorites"]["updatedAt"], "2026-11-01T00:00:00Z")  # unchanged category untouched

    def test_removals_both_ways(self):
        a, b = [7, FUT, FUT + 60, "A", "x"], [8, FUT, FUT + 60, "B", "y"]
        dc = FakeDC({PATH: rvalue([], [a, b])})
        s = self.mk(dc)
        self.run_(s.run())
        s.edit_rems(dele=["7:%d" % FUT])  # Zapp removed a
        self.run_(s.run(push=True))
        self.assertEqual(dc.puts[-1][1]["categories"]["reminders"]["data"]["rows"], [b])
        dc.store[PATH] = rvalue([], [])  # TV removed b
        self.run_(s.run())
        self.assertEqual(s.rems(), [])

    def test_no_category_no_rows_no_write(self):
        dc = FakeDC({PATH: value([1])})
        s = self.mk(dc)
        self.set_local([1])
        self.run_(s.run())
        self.assertEqual(dc.puts, [])
        s.edit_rems([[7, FUT, FUT + 60, "A", "x"]])
        self.run_(s.run(push=True))
        self.assertEqual(dc.puts[-1][1]["categories"]["reminders"]["data"]["rows"], [[7, FUT, FUT + 60, "A", "x"]])

    def test_malformed_left_alone(self):
        v = value([1])
        v["categories"]["reminders"] = {"updatedAt": "x", "data": {"rows": "bad"}}
        dc = FakeDC({PATH: v})
        s = self.mk(dc)
        self.set_local([1])
        s.edit_rems([[7, FUT, FUT + 60, "A", "x"]])
        self.run_(s.run(push=True))
        self.assertEqual(dc.puts, [])  # nothing else changed: no write, bad sub-object untouched
        self.assertEqual(s.rems(), [[7, FUT, FUT + 60, "A", "x"]])  # kept locally
