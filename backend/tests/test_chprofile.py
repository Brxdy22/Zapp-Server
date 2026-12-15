"""1.1 Settings channelProfile: Zapp limited to one Dispatcharr channel profile (channels.py filter, both profile
shapes, fallbacks to all, remap safety, cache key), the settings key, the picker route, the PUT side effects,
favourites / reminders filtered, the dwatch signature. Fakes only, no network."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import channels as chm, db, main
from zapp.channels import Channels, cache_key, profile_ids
from zapp.dwatch import DWatch
from zapp.settings import DEFAULTS, Settings, clean

CH = "/api/channels/channels/"
GR = "/api/channels/groups/"
PR = "/api/channels/profiles/"


def chan(i, g, name=None, tvg=None):
    return {"id": i, "uuid": f"u{i}", "name": name or f"C{i}", "channel_number": i, "channel_group_id": g,
            "tvg_id": tvg}


class DC:
    def __init__(self, profiles=None):
        self.data = {CH: [chan(1, 10), chan(2, 10), chan(3, 20), chan(4, 30)],
                     GR: [{"id": 10, "name": "News"}, {"id": 20, "name": "Sport"}, {"id": 30, "name": "Kids"}],
                     PR: profiles if profiles is not None else [{"id": 7, "name": "Main", "channels": [1, 3]}]}
        self.calls = []
        self.fail = set()

    async def get_json(self, path, **kw):
        self.calls.append(path)
        if path in self.fail:
            raise httpx.ConnectError("down")
        return json.loads(json.dumps(self.data[path]))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def load(self, dc, profile="all"):
        c = Channels(dc, self.conn)
        c.set_profile(profile)
        asyncio.run(c.refresh())
        return c


class Shapes(unittest.TestCase):
    def test_plain_id_list(self):
        self.assertEqual(profile_ids({"channels": [1, 2, 2, "x", None]}), {1, 2})

    def test_membership_entries_honour_enabled(self):
        p = {"channels": [{"channel_id": 1, "enabled": True}, {"channel_id": 2, "enabled": False},
                          {"channel": 3}, {"id": 4, "enabled": True}, {"name": "no id"}, True]}
        self.assertEqual(profile_ids(p), {1, 3, 4})

    def test_unreadable(self):
        self.assertIsNone(profile_ids({"channels": None}))
        self.assertIsNone(profile_ids({}))
        self.assertIsNone(profile_ids("junk"))

    def test_cache_key(self):
        self.assertEqual(cache_key("all"), chm.KEY)
        self.assertEqual(cache_key(7), chm.KEY + ".p7")


class Filter(Base):
    def test_all_never_calls_profiles(self):
        dc = DC()
        c = self.load(dc)
        self.assertNotIn(PR, dc.calls)
        self.assertEqual(len(c.data["channels"]), 4)

    def test_profile_filters_channels_and_groups(self):
        dc = DC()
        c = self.load(dc, 7)
        self.assertEqual([x["id"] for x in c.data["channels"]], [1, 3])
        self.assertEqual([g["id"] for g in c.data["groups"]], [10, 20])
        self.assertEqual(set(c.by_id), {1, 3})
        self.assertEqual(c.all_ids, {1, 2, 3, 4})
        self.assertEqual(set(c.outside), {2, 4})

    def test_membership_shape(self):
        dc = DC([{"id": 7, "name": "Main", "channels": [{"channel_id": 4, "enabled": True},
                                                         {"channel_id": 1, "enabled": False}]}])
        c = self.load(dc, 7)
        self.assertEqual([x["id"] for x in c.data["channels"]], [4])
        self.assertEqual([g["id"] for g in c.data["groups"]], [30])

    def test_fallbacks_to_all(self):
        for name, prof, fail in (("missing", [{"id": 8, "name": "Other", "channels": [1]}], False),
                                 ("empty", [{"id": 7, "name": "Main", "channels": []}], False),
                                 ("only unknown ids", [{"id": 7, "name": "Main", "channels": [99]}], False),
                                 ("unreadable", [{"id": 7, "name": "Main"}], False),
                                 ("call fails", None, True)):
            with self.subTest(name):
                dc = DC(prof)
                if fail:
                    dc.fail.add(PR)
                with self.assertLogs("zapp.channels", "WARNING"):
                    c = self.load(dc, 7)
                self.assertEqual(len(c.data["channels"]), 4)
                self.assertEqual(c.outside, {})

    def test_cache_per_profile_no_stale_blob(self):
        dc = DC()
        self.load(dc)  # "all" blob under the old key
        c = self.load(dc, 7)
        keys = {r[0] for r in self.conn.execute("SELECT key FROM cache WHERE key LIKE 'channels.v2%'")}
        self.assertEqual(keys, {chm.KEY, chm.KEY + ".p7"})
        c2 = Channels(dc, self.conn)
        c2.set_profile(7)
        self.assertEqual([x["id"] for x in c2._load()[0]["channels"]], [1, 3])
        c3 = Channels(dc, self.conn)
        self.assertEqual(len(c3._load()[0]["channels"]), 4)
        self.assertEqual(len(c.data["channels"]), 2)

    def test_set_profile_marks_stale_keeps_list(self):
        c = self.load(DC())
        c.set_profile(7)
        self.assertEqual(c.fetched, 0.0)
        self.assertEqual(len(c.data["channels"]), 4)  # served until the refresh lands
        c.set_profile("bad")
        self.assertEqual(c.profile, "all")


class RemapSafety(Base):
    def test_filtered_out_ids_keep_favourites_and_hidden(self):
        dc = DC()
        self.load(dc)  # chan_keys for 1..4
        # channel 2 (filtered out) has a twin with the same tvg_id elsewhere: an unsafe remap would move it
        dc.data[CH] = [chan(1, 10), chan(2, 10, tvg="t"), chan(3, 20, tvg="t2"), chan(4, 30)]
        self.conn.execute("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (1, 2, 0), (1, 4, 1)")
        self.conn.execute("INSERT INTO hidden_channels (profile_id, channel_id) VALUES (1, 4)")
        self.conn.commit()
        c = self.load(dc, 7)
        self.assertEqual(set(c.by_id), {1, 3})
        favs = [r[0] for r in self.conn.execute("SELECT channel_id FROM favourites ORDER BY pos")]
        self.assertEqual(favs, [2, 4])
        self.assertEqual([r[0] for r in self.conn.execute("SELECT channel_id FROM hidden_channels")], [4])
        self.assertEqual(c.moved["channels"], 0)

    def test_gone_id_still_moves(self):
        dc = DC()
        self.load(dc)
        self.conn.execute("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (1, 3, 0)")
        self.conn.commit()
        dc.data[CH] = [chan(1, 10), chan(2, 10), {**chan(5, 20), "uuid": "u3"}, chan(4, 30)]  # 3 made again as 5
        dc.data[PR] = [{"id": 7, "name": "Main", "channels": [1, 5]}]
        c = self.load(dc, 7)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT channel_id FROM favourites")], [5])
        self.assertEqual(c.moved["channels"], 1)


class SettingKey(unittest.TestCase):
    def test_default_and_validation(self):
        self.assertEqual(DEFAULTS["channelProfile"], "all")
        self.assertEqual(clean({"channelProfile": "all"}), {"channelProfile": "all"})
        self.assertEqual(clean({"channelProfile": 7}), {"channelProfile": 7})
        for bad in ("7", 0, -1, 1.5, True, None, "All", [7], 10 ** 12):
            with self.subTest(bad=bad):
                self.assertIsNone(clean({"channelProfile": bad}))


class FakeGuide:
    def __init__(self):
        self.n = 0
        self.offsets = {}

    async def refresh(self):
        self.n += 1


class FakeHidden:
    def __init__(self):
        self.n = 0

    def reload(self):
        self.n += 1


class Routes(Base):
    def setUp(self):
        super().setUp()
        self.dc = DC([{"id": 7, "name": "main", "channels": [1, 3]},
                      {"id": 9, "name": "Adults", "channels": [{"channel_id": 2, "enabled": True},
                                                               {"channel_id": 4, "enabled": False}]}])
        st = SimpleNamespace()
        st.settings = Settings(self.conn)
        st.dc = self.dc
        st.channels = Channels(self.dc, self.conn)
        st.guide, st.hidden = FakeGuide(), FakeHidden()
        st.dwatch = SimpleNamespace(rev=0)
        st.db = self.conn
        st.sync = SimpleNamespace(local=lambda: [4, 1, 2], rems=lambda: [[1, 10, 20, "A", "C1"], [2, 10, 20, "B", "C2"]],
                                  rem_rev=3)
        app = Starlette(routes=[Route("/api/settings", main.settings_get_put, methods=["GET", "PUT"]),
                                Route("/api/settings/channel-profiles", main.channel_profiles),
                                Route("/api/favourites", main.favourites),
                                Route("/api/reminders", main.reminders, methods=["GET", "POST"])])
        for k, v in vars(st).items():
            setattr(app.state, k, v)
        self.st = st
        self.c = TestClient(app)
        self.c.__enter__()

    def tearDown(self):
        self.c.__exit__(None, None, None)
        super().tearDown()

    def wait(self):
        async def go():
            for t in list(main._PROF_TASKS):
                await t
        self.c.portal.call(go)

    def test_picker_lists_profiles_with_counts(self):
        d = self.c.get("/api/settings/channel-profiles").json()
        self.assertEqual(d, {"current": "all", "profiles": [{"id": 9, "name": "Adults", "count": 1},
                                                            {"id": 7, "name": "main", "count": 2}]})

    def test_picker_502_when_down(self):
        self.dc.fail.add(PR)
        self.assertEqual(self.c.get("/api/settings/channel-profiles").status_code, 502)

    def test_put_switches_refreshes_and_filters(self):
        self.c.portal.call(self.st.channels.refresh)
        self.assertEqual(self.c.get("/api/favourites").json(), [4, 1, 2])  # "all": unchanged
        r = self.c.put("/api/settings", json={"channelProfile": 7})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["channelProfile"], 7)
        self.wait()
        self.assertEqual(set(self.st.channels.by_id), {1, 3})
        self.assertEqual((self.st.guide.n, self.st.hidden.n, self.st.dwatch.rev), (1, 1, 1))
        self.assertEqual(self.c.get("/api/favourites").json(), [1])
        self.assertEqual(self.c.get("/api/reminders").json()["rows"], [[1, 10, 20, "A", "C1"]])
        self.assertEqual(self.c.get("/api/settings/channel-profiles").json()["current"], 7)
        # same value again: no refresh
        self.c.put("/api/settings", json={"channelProfile": 7})
        self.wait()
        self.assertEqual(self.st.dwatch.rev, 1)
        self.assertEqual(self.c.put("/api/settings", json={"channelProfile": "7"}).status_code, 400)
        self.c.put("/api/settings", json={"channelProfile": "all"})
        self.wait()
        self.assertEqual(len(self.st.channels.by_id), 4)
        self.assertEqual(self.st.dwatch.rev, 2)
        self.assertEqual(self.c.get("/api/favourites").json(), [4, 1, 2])

    def test_dvr_rule_names_cover_filtered_out_channels(self):
        self.st.channels.set_profile(7)
        self.c.portal.call(self.st.channels.refresh)
        rows = main._chan_rows(self.st)
        self.assertEqual(rows[2]["name"], "C2")
        self.assertEqual(rows[1]["name"], "C1")


class Sig(unittest.TestCase):
    SUM, EPG = "/api/channels/channels/summary/", "/api/epg/sources/"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        data = {self.SUM: [{"id": 1}], self.EPG: [], PR: [{"id": 7, "channels": [1]}]}
        self.data = data
        self.calls = []

        class D:
            async def get(s, path, **kw):
                self.calls.append(path)
                return httpx.Response(200, content=json.dumps(data[path]).encode(),
                                      request=httpx.Request("GET", "http://x" + path))

        class Part:
            profile = "all"
            n = 0

            async def refresh(s):
                s.n += 1

        self.ch, self.gd = Part(), Part()
        self.w = DWatch(D(), self.conn, self.ch, self.gd, None)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def once(self):
        return asyncio.run(self.w.run_once())

    def test_all_ignores_profiles(self):
        self.once()
        self.data[PR] = [{"id": 7, "channels": [1, 2]}]
        self.once()
        self.assertNotIn(PR, self.calls)
        self.assertEqual(self.ch.n, 0)

    def test_profile_membership_change_refreshes(self):
        self.ch.profile = 7
        self.once()
        self.once()
        self.assertEqual(self.ch.n, 0)
        self.data[PR] = [{"id": 7, "channels": [1, 2]}]
        self.once()
        self.assertIn(PR, self.calls)
        self.assertEqual((self.ch.n, self.gd.n, self.w.rev), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
