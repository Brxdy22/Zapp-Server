"""dev91 (1.0 plan S7): per-source EPG time offset. Settings validation + clamping, the shift itself (+/-, day
boundary, DST change day), the Guide's view cache and padded fetch, reminders in guide time, the sources route."""
import asyncio
import datetime as dt
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import auth, db, main, profiles, settings
from zapp import guide as G
from zapp.guide import Guide, chan_offsets, pad_of, shift
from zapp.settings import Settings, clean, fix_offsets
from zapp.sync import FavSync


def prog(t, s, e):
    return {"title": t, "start": s, "end": e, "description": ""}


class Clean(unittest.TestCase):
    def test_default_zero_nothing_saved(self):
        self.assertEqual(settings.DEFAULTS["epgOffsets"], {})
        self.assertEqual(clean({"epgOffsets": {}}), {"epgOffsets": {}})
        self.assertEqual(clean({"epgOffsets": {"3": 0}}), {"epgOffsets": {}})  # 0 = no change, not kept

    def test_plus_minus_and_clamp(self):
        self.assertEqual(clean({"epgOffsets": {"3": 60, "4": -90}}), {"epgOffsets": {"3": 60, "4": -90}})
        self.assertEqual(clean({"epgOffsets": {"3": 721, "4": -5000, "5": 720}}),
                         {"epgOffsets": {"3": 720, "4": -720, "5": 720}})
        self.assertEqual(fix_offsets({"1": -720, "2": 0}), {"1": -720})

    def test_refused(self):
        for bad in ([], "60", {"x": 60}, {"3": 1.5}, {"3": "60"}, {"3": True}, {"": 5}, {"1" * 13: 5},
                    {str(i): 1 for i in range(settings.OFF_KEYS + 1)}):
            self.assertIsNone(clean({"epgOffsets": bad}), bad)

    def test_stored_bad_row_falls_back(self):
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        try:
            s = Settings(conn)
            conn.execute("INSERT INTO settings (key, value) VALUES ('epgOffsets', '{\"3\": \"x\"}')")
            self.assertEqual(s.get()["settings"]["epgOffsets"], {})
            s.put({"epgOffsets": {"3": 30}})
            self.assertEqual(s.get()["settings"]["epgOffsets"], {"3": 30})
        finally:
            conn.close()
            tmp.cleanup()


class Shift(unittest.TestCase):
    D = {"1": [prog("a", "2026-11-18T03:00:00Z", "2026-11-18T05:00:00Z")],
         "2": [prog("b", "2026-11-18T23:30:00Z", "2026-11-19T00:30:00Z")]}

    def test_zero_is_identity(self):
        self.assertIs(shift(self.D, {}), self.D)

    def test_plus_minus_and_untouched(self):
        out = shift(self.D, {"1": 90})
        self.assertEqual((out["1"][0]["start"], out["1"][0]["end"]), ("2026-11-18T04:30:00Z", "2026-11-18T06:30:00Z"))
        self.assertIs(out["2"], self.D["2"])  # no offset: shared, not copied
        self.assertEqual(self.D["1"][0]["start"], "2026-11-18T03:00:00Z")  # source data never changed
        out = shift(self.D, {"1": -720})
        self.assertEqual(out["1"][0]["start"], "2026-11-17T15:00:00Z")

    def test_day_boundary(self):
        out = shift(self.D, {"2": 60})
        self.assertEqual((out["2"][0]["start"], out["2"][0]["end"]), ("2026-11-19T00:30:00Z", "2026-11-19T01:30:00Z"))
        out = shift(self.D, {"2": -30})
        self.assertEqual(out["2"][0]["start"], "2026-11-18T23:00:00Z")
        self.assertEqual(out["2"][0]["end"], "2026-11-19T00:00:00Z")

    def test_dst_change_day(self):
        # US spring forward 2026-03-08 02:00 local: 01:30 EST + 60 min -> 03:30 EDT, still a 1 h show
        d = {"1": [prog("x", "2026-03-08T06:30:00Z", "2026-03-08T07:30:00Z")]}
        p = shift(d, {"1": 60})["1"][0]
        ny = ZoneInfo("America/New_York")
        s = dt.datetime.fromisoformat(p["start"][:-1] + "+00:00").astimezone(ny)
        e = dt.datetime.fromisoformat(p["end"][:-1] + "+00:00").astimezone(ny)
        self.assertEqual((s.hour, s.minute, str(s.tzname())), (3, 30, "EDT"))
        self.assertEqual(e - s, dt.timedelta(hours=1))
        # fall back 2026-11-01: 01:30 EDT + 60 min -> 01:30 EST (the repeated hour), UTC +1 h
        d = {"1": [prog("y", "2026-11-01T05:30:00Z", "2026-11-01T06:00:00Z")]}
        p = shift(d, {"1": 60})["1"][0]
        self.assertEqual(p["start"], "2026-11-01T06:30:00Z")
        self.assertEqual(dt.datetime.fromisoformat(p["start"][:-1] + "+00:00").astimezone(ny).tzname(), "EST")

    def test_chan_offsets_and_pad(self):
        chans = [{"id": 1, "epg": 9}, {"id": 2, "epg": 10}, {"id": 3}]
        self.assertEqual(chan_offsets(chans, {9: 5, 10: 6}, {"5": 30}), {"1": 30})
        self.assertEqual(chan_offsets(chans, None, {"5": 30}), {})
        self.assertEqual(chan_offsets(chans, {9: 5}, {}), {})
        self.assertEqual((pad_of({}), pad_of({"1": -200, "2": 90})), (0, 200))


class FakeDc:
    def __init__(self):
        self.calls = []
        self.json_calls = 0

    async def get(self, path, params=None, timeout=None):
        self.calls.append(params)
        lo = params["start"]
        data = [{"tvg_id": "t1", "title": "A", "start_time": "2026-11-18T03:00:00Z", "end_time": "2026-11-18T05:00:00Z"},
                {"tvg_id": "t2", "title": "B", "start_time": "2026-11-18T03:00:00Z", "end_time": "2026-11-18T05:00:00Z"},
                {"tvg_id": "t1", "title": "now", "start_time": lo, "end_time": params["end"]}]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": data})

    async def get_json(self, path):
        self.json_calls += 1
        assert path == "/api/epg/epgdata/"
        return [{"id": 9, "tvg_id": "t1", "epg_source": 5}, {"id": 10, "tvg_id": "t2", "epg_source": 6}]


class FakeChannels:
    def __init__(self):
        self.d = {"channels": [{"id": 1, "uuid": "u1", "tvg_id": "t1", "epg": 9},
                               {"id": 2, "uuid": "u2", "tvg_id": "t2", "epg": 10}], "groups": []}

    async def get(self):
        return self.d


class GuideView(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.dc = FakeDc()
        self.g = Guide(self.dc, FakeChannels(), self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_default_no_shift_no_extra_request(self):
        async def go():
            await self.g.body(12)
            self.assertEqual(self.dc.json_calls, 1)  # dev133: one EPG data read (tvg_id map) with the fetch
            await self.g.body(12)
            self.assertEqual(self.dc.json_calls, 1)  # cached: guide open adds no request
            self.assertIs(await self.g.view(self.g.data), self.g.data)
            lo, hi = self.dc.calls[0]["start"], self.dc.calls[0]["end"]
            self.assertEqual((lo, hi), self.g.span)  # not padded
        asyncio.run(go())

    def test_offset_shifts_once_and_pads_fetch(self):
        n = {"shift": 0}
        real = G.shift

        def counting(d, o):
            n["shift"] += 1
            return real(d, o)

        async def go():
            G.shift = counting
            try:
                self.g.set_offsets({"5": 120})
                await self.g.body(26)
                c = self.dc.calls[0]
                lo, hi = self.g.span
                self.assertEqual(c["start"], G._plus(lo, -120 * 60))  # fetch range grown by the offset
                self.assertEqual(c["end"], G._plus(hi, 120 * 60))
                v = await self.g.view(self.g.data)
                self.assertEqual(v["1"][0]["start"], "2026-11-18T05:00:00Z")  # source 5: +2 h
                self.assertEqual(v["2"][0]["start"], "2026-11-18T03:00:00Z")  # source 6: none
                self.assertEqual(self.g.data["1"][0]["start"], "2026-11-18T03:00:00Z")  # raw kept
                for _ in range(5):
                    await self.g.body(26)
                    await self.g.view(self.g.data)
                self.assertEqual(n["shift"], 1)  # once per data object, not per request
                self.assertEqual(self.dc.json_calls, 1)
                # body: the shifted current programme still covers now (padded fetch)
                b = json.loads((await self.g.body(2)).raw)
                now = G._iso(dt.datetime.now(dt.timezone.utc))
                cur = [p for p in b["channels"]["1"] if p["start"] <= now < p["end"]]
                self.assertEqual([p["title"] for p in cur], ["now"])
                # change: new view, cached again; back to 0: the raw data itself
                self.g.set_offsets({"5": -60})
                v2 = await self.g.view(self.g.data)
                self.assertEqual(v2["1"][0]["start"], "2026-11-18T02:00:00Z")
                self.assertEqual(n["shift"], 2)
                self.g.set_offsets({})
                self.assertIs(await self.g.view(self.g.data), self.g.data)
            finally:
                G.shift = real
        asyncio.run(go())

    def test_grow_refreshes_in_background(self):
        async def go():
            await self.g.body(12)
            self.g.set_offsets({"5": 30})
            self.assertGreater(time.time() - self.g.fetched, G.TTL)  # stale: background refresh
            self.assertLess(time.time() - self.g.fetched, G.HARD)  # never a blocking one
            f = self.g.fetched
            self.g.set_offsets({"5": 15})  # smaller: no refetch needed
            self.assertEqual(self.g.fetched, f)
            self.g.set_offsets({"5": 15})  # same: nothing
        asyncio.run(go())

    def test_chunk_shifted_too(self):
        async def go():
            self.g.set_offsets({"5": 45})
            await self.g.body(12)
            n = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
            lo, hi = G._iso(n + dt.timedelta(days=2)), G._iso(n + dt.timedelta(days=3))
            b = json.loads((await self.g.range_body(lo, hi)).raw)
            self.assertEqual(self.dc.calls[-1], {"start": G._plus(lo, -45 * 60), "end": G._plus(hi, 45 * 60)})
            p = b["channels"]["1"][0]
            self.assertEqual(p["start"], G._plus(lo, 0))  # "now" spans the padded range; shifted +45 = lo
        asyncio.run(go())


class FakeGuide:
    def __init__(self, off):
        self.offsets = {"5": 1} if off else {}
        self.off = off

    async def chan_off(self):
        return self.off

    def set_offsets(self, o):
        self.set = o


class Reminders(unittest.TestCase):
    KEYS = ("db", "auth", "profiles", "sync", "guide")
    FUT = 4_000_000_000

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = c
        st.auth = auth.Auth(c, required=False)
        st.profiles = profiles.Profiles(c)
        st.sync = self.sy = FavSync(None, c, "off")
        st.guide = FakeGuide({"7": 90})
        self.c = TestClient(main.app)

    def tearDown(self):
        for k in self.KEYS:
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def test_guide_time_in_source_time_stored(self):
        F = self.FUT
        r = self.c.post("/api/reminders", json={"add": [[7, F, F + 60, "S", "C"], [8, F, F + 60, "T", "D"]]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["rows"], [[7, F, F + 60, "S", "C"], [8, F, F + 60, "T", "D"]])  # guide time out
        stored = {x[0]: x for x in self.sy.rems()}
        self.assertEqual(stored[7][1:3], [F - 5400, F - 5400 + 60])  # source time kept + synced to AerioTV
        self.assertEqual(stored[8][1:3], [F, F + 60])
        r = self.c.post("/api/reminders", json={"del": [f"7:{F}"]})  # the key the guide shows
        self.assertEqual(r.json()["rows"], [[8, F, F + 60, "T", "D"]])

    def test_offset_change_moves_old_reminders(self):
        F = self.FUT
        self.c.post("/api/reminders", json={"add": [[7, F, F + 60, "S", "C"]]})
        main._inner.state.guide = FakeGuide({"7": 30})
        self.assertEqual(self.c.get("/api/reminders").json()["rows"][0][1], F - 5400 + 1800)
        main._inner.state.guide = FakeGuide({})
        self.assertEqual(self.c.get("/api/reminders").json()["rows"][0][1], F - 5400)

    def test_slack_keeps_reminder_moved_later(self):
        now = int(time.time())
        self.sy.set_rems([])
        main._inner.state.guide = FakeGuide({"7": 300})
        main._apply_offsets(main._inner.state, {"5": 300})
        self.assertEqual(self.sy.rem_slack, 300 * 60)
        s = now + 3 * 3600  # guide: starts in 3 h; source end (s - 5 h + 1 h) is already past
        r = self.c.post("/api/reminders", json={"add": [[7, s, s + 3600, "S", "C"]]})
        self.assertEqual(r.json()["rows"], [[7, s, s + 3600, "S", "C"]])
        main._apply_offsets(main._inner.state, {"5": -60})
        self.assertEqual(self.sy.rem_slack, 0)


class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

        class Dc:
            async def get_json(self, path):
                assert path == "/api/epg/sources/"
                return [{"id": 6, "name": "b src", "source_type": "xmltv"}, {"id": 5, "name": "A src", "source_type": "xmltv"},
                        {"name": "no id"}, "junk"]

        app = Starlette(routes=[Route("/api/settings", main.settings_get_put, methods=["GET", "PUT"]),
                                Route("/api/settings/epg-sources", main.epg_sources)])
        app.state.settings = Settings(self.conn)
        app.state.dc = Dc()
        app.state.guide = self.g = FakeGuide({})
        self.c = TestClient(app)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_put_applies_to_guide_and_sources_list(self):
        r = self.c.put("/api/settings", json={"epgOffsets": {"5": 900, "6": 0}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["epgOffsets"], {"5": 720})
        self.assertEqual(self.g.set, {"5": 720})
        d = self.c.get("/api/settings/epg-sources").json()
        self.assertEqual(d["max"], 720)
        self.assertEqual(d["sources"], [{"id": 5, "name": "A src", "type": "xmltv", "offset": 720},
                                        {"id": 6, "name": "b src", "type": "xmltv", "offset": 0}])
        self.assertEqual(self.c.put("/api/settings", json={"epgOffsets": {"5": 1.5}}).status_code, 400)
        self.assertEqual(self.g.set, {"5": 720})  # refused: unchanged


if __name__ == "__main__":
    unittest.main()
