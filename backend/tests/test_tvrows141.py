"""dev141 TV home rows v2 (tvrows.py): fav now / next, group / collection / Live now rows from the profile pref
tvRows, wake, full: 1, kid filter, ETag stable inside a programme, no sports lease / loop / map read, pref
validation, warm build time. No network."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace

from zapp import main, profiles, sports, tvrows

import test_tvrows as tr

T0 = 1_800_000_000  # :00 of some hour (UTC)
ISO = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731

DATA = {"channels": [{"id": 1, "group_id": 10, "name": "News 1", "number": 1, "uuid": "u1", "logo_id": 7},
                     {"id": 3, "group_id": 20, "name": "Toons", "number": 3, "uuid": "u3"},
                     {"id": 4, "group_id": 20, "name": "Toons 2", "number": 4, "uuid": "u4"},
                     {"id": 5, "group_id": 30, "name": "Event 1", "number": 5000, "uuid": "u5", "logo_id": 9},
                     {"id": 6, "group_id": 20, "name": "Kid Event", "number": 5001, "uuid": "u6"}],
        "groups": [{"id": 10, "name": "News"}, {"id": 20, "name": "Kids"}, {"id": 30, "name": "Events"}]}


def prog(title, s, e):
    return {"title": title, "start": ISO(s), "end": ISO(e), "description": ""}


PROGS = {"1": [prog("Old", T0 - 7200, T0 - 1800), prog("News A", T0 - 1800, T0 + 1800),
               prog("News B", T0 + 1800, T0 + 5400)],
         "3": [prog("Toon", T0 - 600, T0 + 600), prog("Toon 2", T0 + 600, T0 + 2400)]}


def managed():
    def r(cid, eid, t, aa, ha):
        return {"dispatcharr_channel_id": cid, "event_id": eid, "event_provider": "espn", "league": "nfl",
                "sport": "football", "away_team": "Away", "home_team": "Home", "away_team_abbrev": aa,
                "home_team_abbrev": ha, "event_date": ISO(t)}
    return sports.parse_managed({"channels": [r(5, "e5", T0 - 3600, "BOS", "NYJ"), r(6, "e6", T0 + 900, "KCC", "DEN")]})


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class RowsV2(unittest.TestCase):
    KEYS = tr.Rows.KEYS
    add = tr.Rows.add
    tv = tr.Rows.tv

    def setUp(self):
        tr.Rows.setUp(self)
        st = self.S = main._inner.state
        by_id = {c["id"]: c for c in DATA["channels"]}

        async def get():
            return DATA

        async def find(cid):
            return by_id.get(cid)

        st.channels = SimpleNamespace(get=get, find=find, data=DATA)
        self.progs = PROGS

        async def mem():
            return self.progs

        st.guide = SimpleNamespace(mem=mem)
        self.clk = Clock(T0)
        tvrows._now = self.clk
        st.sports = self.sp = sports.Sports(st.channels, st.hidden, clock=self.clk)
        self.sp.rows = managed()
        self.sp.sc[("nfl", "e5")] = {"as": 21, "hs": 17, "st": "in", "clk": "Q3 4:12", "late": False,
                                     "close": True, "aa": "BOS", "ha": "NYJ", "fin": 0}
        st.chancolls = SimpleNamespace(rows=lambda pid: [(2, "Mine", ["u3", "u1", "gone"])] if pid == 1 else [],
                                       _order=lambda v: {c["uuid"]: i for i, c in enumerate(v["channels"])})

    def tearDown(self):
        tvrows._now = time.time
        for x in ("guide", "sports", "chancolls"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tr.Rows.tearDown(self)

    def kid_on(self):
        tr.Rows.kid_on(self)  # kid: group 20 only

    def rows(self, h, **hd):
        r = self.c.get("/api/tv/rows", headers={**h, **hd})
        self.assertIn(r.status_code, (200, 304), r.text)
        return r

    def no_sports_work(self):
        self.assertFalse(self.sp.running())
        self.assertEqual((self.sp.lease, self.sp.calls), (0, 0))
        self.assertIsNone(self.sp._map_task)
        self.assertEqual(self.sp.map_try, 0)

    # ---- shape ------------------------------------------------------------------------------------------------
    def test_default_live_row_fav_now_next_wake(self):
        _, h = self.tv()
        d = self.rows(h).json()
        self.assertEqual(d["full"], 1)
        self.assertEqual([f["id"] for f in d["fav"]], [1, 3])
        f1, f3 = d["fav"]
        self.assertEqual(f1["img"], "/api/logo/7")
        self.assertEqual(f1["now"], {"t": "News A", "s": T0 - 1800, "e": T0 + 1800})
        self.assertEqual(f1["nx"], {"t": "News B", "s": T0 + 1800})
        self.assertEqual(f3["now"], {"t": "Toon", "s": T0 - 600, "e": T0 + 600})
        # default (pref never set): Live now only
        self.assertEqual([(r["k"], r["name"]) for r in d["rows"]], [("live", "Live now")])
        live = d["rows"][0]["items"]
        self.assertEqual([(i["id"], i["n"]) for i in live], [(5, "BOS @ NYJ 21-17 Q3 4:12"), (6, "KCC @ DEN")])
        self.assertEqual(live[0]["d"], "Event 1 · NFL")
        self.assertEqual(live[0]["img"], "/api/logo/9")
        self.assertNotIn("now", live[0])
        # wake: earliest of programme ends (T0+600, T0+1800) and pre game start (T0+900)
        self.assertEqual(d["wake"], T0 + 600)
        self.no_sports_work()

    def test_group_and_collection_rows_order_and_cap(self):
        r = self.c.put("/api/profiles/prefs", json={"tvRows": [{"k": "g:20"}, {"k": "c:2"}, {"k": "live"},
                                                               {"k": "g:99"}]})
        self.assertEqual(r.status_code, 200, r.text)
        _, h = self.tv()
        d = self.rows(h).json()
        self.assertEqual([(r["k"], r["name"]) for r in d["rows"]], [("g:20", "Kids"), ("c:2", "Mine"), ("live", "Live now")])
        self.assertEqual([i["id"] for i in d["rows"][0]["items"]], [3, 4, 6])
        self.assertEqual([i["id"] for i in d["rows"][1]["items"]], [1, 3])  # guide order, gone uuid skipped
        self.assertEqual(d["rows"][0]["items"][0]["now"]["t"], "Toon")
        self.assertNotIn("now", d["rows"][0]["items"][1])  # no guide data: omitted
        # explicit [] = no extra rows
        self.c.put("/api/profiles/prefs", json={"tvRows": []})
        self.assertEqual(self.rows(h).json()["rows"], [])
        # cap 30 per row
        many = {"channels": [{"id": 100 + i, "group_id": 50, "name": f"C{i}"} for i in range(45)],
                "groups": [{"id": 50, "name": "Big"}]}

        async def get():
            return many
        self.S.channels = SimpleNamespace(get=get, data=many)
        self.c.put("/api/profiles/prefs", json={"tvRows": [{"k": "g:50"}]})
        self.assertEqual(len(self.rows(h).json()["rows"][0]["items"]), tvrows.ROW_MAX)

    def test_empty_live_row_still_sent(self):
        self.sp.rows = []
        _, h = self.tv()
        d = self.rows(h).json()
        self.assertEqual(d["rows"], [{"k": "live", "name": "Live now", "items": []}])
        self.S.sports = None
        self.assertEqual(self.rows(h).json()["rows"][0]["items"], [])

    def test_kid_filter_group_and_live(self):
        self.kid_on()
        self.pr.set_prefs(self.kid, {"tvRows": [{"k": "g:10"}, {"k": "g:20"}, {"k": "live"}]})
        _, h = self.tv(self.kid)
        d = self.rows(h).json()
        self.assertTrue(d["kid"])
        self.assertEqual([r["k"] for r in d["rows"]], ["g:20", "live"])  # News is not a kid group: no row
        self.assertEqual([i["id"] for i in d["rows"][0]["items"]], [3, 4, 6])
        self.assertEqual([i["id"] for i in d["rows"][1]["items"]], [6])  # event 5 is outside the kid's groups
        self.assertEqual(d["wake"], T0 + 600)  # Toon ends before the kid game starts (T0 + 900)
        self.no_sports_work()

    def test_etag_stable_inside_programme_changes_at_boundary(self):
        self.sp.rows = []
        _, h = self.tv()
        a = self.rows(h)
        tag = a.headers["etag"]
        for dt in (1, 120, 599):
            self.clk.t = T0 + dt
            r = self.rows(h, **{"If-None-Match": tag})
            self.assertEqual(r.status_code, 304, dt)
        self.clk.t = T0 + 600  # Toon ends
        r = self.rows(h, **{"If-None-Match": tag})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["fav"][1]["now"]["t"], "Toon 2")
        self.assertEqual(d["wake"], T0 + 1800)

    def test_score_change_changes_etag(self):
        _, h = self.tv()
        tag = self.rows(h).headers["etag"]
        self.sp.sc[("nfl", "e5")] = {**self.sp.sc[("nfl", "e5")], "hs": 24}
        self.sp.rev += 1
        r = self.rows(h, **{"If-None-Match": tag})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["rows"][0]["items"][0]["n"], "BOS @ NYJ 21-24 Q3 4:12")

    def test_no_guide_in_memory(self):
        self.progs = None
        self.sp.rows = []
        _, h = self.tv()
        d = self.rows(h).json()
        self.assertNotIn("now", d["fav"][0])
        self.assertNotIn("wake", d)

    def test_pref_validation(self):
        ok = [[], [{"k": "live"}], [{"k": "g:1"}, {"k": "c:2"}, {"k": "g:3"}, {"k": "live"}],
              [{"k": "g:1"}, {"k": "g:1"}]]
        for v in ok:
            self.assertEqual(self.c.put("/api/profiles/prefs", json={"tvRows": v}).status_code, 200, v)
        self.assertEqual(self.c.get("/api/profiles/prefs").json()["prefs"]["tvRows"], [{"k": "g:1"}])  # dupe dropped
        bad = ["live", {"k": "live"}, [{"k": "g:1"}, {"k": "g:2"}, {"k": "g:3"}, {"k": "g:4"}],
               [{"k": "x:1"}], [{"k": "g:abc"}], [{"k": "c:" + "a" * 36}], [{"k": "live", "x": 1}], ["live"],
               [{"k": "live"}] * 2 + [{"k": "g:1"}] * 2 + [{"k": "g:2"}], [{"k": 3}]]
        for v in bad:
            self.assertEqual(self.c.put("/api/profiles/prefs", json={"tvRows": v}).status_code, 400, v)
        self.assertIsNone(profiles._tvrows([{"k": "g:1"}, {"k": "g:2"}, {"k": "c:3"}, {"k": "g:4"}]))


class Pure(unittest.TestCase):
    def test_live_item_text(self):
        ctx = tvrows._Ctx(None, T0)
        c = {"id": 5, "name": "Ev", "logo_id": 2}
        e = {"st": "in", "aa": "AA", "ha": "HH", "as": 3, "hs": None, "clk": "", "lg": "NHL", "t": T0}
        self.assertEqual(tvrows._live_item(ctx, e, c)["n"], "AA @ HH")
        e = {"st": "pre", "aa": "", "a": "", "ha": "HH", "lg": "", "t": T0 + 60}
        f = tvrows._live_item(ctx, e, c)
        self.assertEqual((f["n"], f["d"]), ("Ev", "Ev"))
        self.assertEqual(ctx.wake, T0 + 60)

    def test_guide_mem_never_fetches(self):
        from zapp.guide import Guide

        class NoNet:
            async def get(self, *a, **k):
                raise AssertionError("fetch")
            get_json = get
        g = Guide(NoNet(), None, None)
        self.assertIsNone(asyncio.run(g.mem()))
        g.data = PROGS
        self.assertIs(asyncio.run(g.mem()), PROGS)
        g.offsets = {"1": 30}  # offset set, source map never read: no shifted copy = None, no read
        self.assertIsNone(asyncio.run(g.mem()))

    def test_warm_build_time(self):
        """Warm /api/tv/rows build on a big list: 3000 channels, 30 favourites, 3 group rows + live."""
        chans = [{"id": i, "group_id": i % 40, "name": f"Ch {i}", "number": i, "uuid": f"u{i}", "logo_id": i}
                 for i in range(1, 3001)]
        data = {"channels": chans, "groups": [{"id": g, "name": f"G{g}"} for g in range(40)]}
        progs = {str(i): [prog(f"P{i}.{k}", T0 - 3600 + k * 1800, T0 - 1800 + k * 1800) for k in range(54)]
                 for i in range(1, 3001)}
        sp = sports.Sports(clock=lambda: T0)
        sp.rows = [{"cid": i, "eid": f"e{i}", "prov": "espn", "league": "nba", "sport": "basketball", "a": f"A{i}",
                    "h": "H", "aa": "AAA", "ha": "HHH", "t": T0 - 600} for i in range(2000, 2060)]

        async def get():
            return data

        async def mem():
            return progs

        async def resume_list(pid):
            return []

        st = SimpleNamespace(channels=SimpleNamespace(get=get), guide=SimpleNamespace(mem=mem), sports=sp,
                             playback=SimpleNamespace(resume_list=resume_list), sync=None,
                             profiles=SimpleNamespace(prefs_of=lambda pid: {"tvRows": [
                                 {"k": "g:1"}, {"k": "g:2"}, {"k": "g:3"}, {"k": "live"}]}),
                             db=SimpleNamespace(execute=lambda q, a: [(i,) for i in range(100, 3000, 97)]))

        async def run(n):
            await tvrows.build(st, 2, T0)  # cold: memo of the view, epoch cache
            t = time.perf_counter()
            for _ in range(n):
                d = await tvrows.build(st, 2, T0)
            return (time.perf_counter() - t) / n * 1000, d

        ms, d = asyncio.run(run(50))
        body = json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode()
        print(f"\n[tvrows141] warm build {ms:.3f} ms, body {len(body)} B")
        self.assertEqual([len(r["items"]) for r in d["rows"]], [30, 30, 30, 30])
        self.assertEqual(len(d["fav"]), 30)
        self.assertLess(ms, 10)  # target < 2 ms; loose bound for slow CI
        self.assertFalse(sp.running())


if __name__ == "__main__":
    unittest.main()
