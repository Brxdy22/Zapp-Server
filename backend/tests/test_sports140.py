"""dev140 Live now + score chips (sports.py): Teamarr map parse + join, ESPN parse fixtures (in, half, final,
postponed, garbage), league path table, window / phases, ONE loop for many clients under a lease, NCAA group
order, backoff, rev only on change, /api/sports/now ETag + 304, /api/sync "sp" + ?sp=1 lease, kid filter,
Teamarr down fallback, follow pref validation. Fixtures: real responses saved once (trimmed). No network."""
import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

import subprocess
import sys

from zapp import db, main, profiles, sports
from zapp.hidden import Hidden
from zapp.kids import Kids

FX = Path(__file__).parent / "sports_fx"
TA = "http://teamarr.test"  # TEAMARR_URL is empty (off) by default since 1.0-rc1


def fx(name):
    return json.loads((FX / name).read_text())


MANAGED = fx("teamarr_managed.json")
NCAAM = fx("espn_ncaam.json")
NBA = fx("espn_nba.json")
NHL = fx("espn_nhl.json")
T0 = 1_797_000_000  # a fixed "now"


class Resp:
    def __init__(self, status, data):
        self.status_code = status
        self._d = data

    def json(self):
        return copy.deepcopy(self._d)


class FakeHttp:
    """Teamarr + ESPN stand-in: records calls; per-path answers; optional failure; counts concurrency."""

    def __init__(self, managed=MANAGED):
        self.managed = managed
        self.boards = {}  # "<sport>/<league>" -> (status, data) or {group: data}
        self.tsdb = {}  # TheSportsDB event id -> lookupevent answer
        self.calls = []
        self.fail = set()
        self.live = self.peak = 0

    async def get(self, url, params=None, timeout=None):
        if url.endswith("/api/v1/settings/durations"):  # side read, kept out of the call log
            self.dur_calls = getattr(self, "dur_calls", 0) + 1
            return Resp(200, getattr(self, "durs", {}))
        self.calls.append((url, dict(params or {})))
        self.live += 1
        self.peak = max(self.peak, self.live)
        try:
            await asyncio.sleep(0)
            if url.endswith("/api/v1/channels/managed"):
                if "teamarr" in self.fail:
                    raise OSError("down")
                return Resp(200, self.managed)
            if url.endswith("/lookupevent.php"):
                if "tsdb" in self.fail:
                    raise OSError("down")
                return Resp(200, self.tsdb.get((params or {}).get("id"), {"events": None}))
            path = url.split("/sports/", 1)[1].rsplit("/scoreboard", 1)[0]
            if path in self.fail:
                raise OSError("down")
            b = self.boards.get(path, {"events": []})
            if isinstance(b, dict) and "events" not in b:  # per group
                b = b.get((params or {}).get("groups"), {"events": []})
            return Resp(200, b)
        finally:
            self.live -= 1


def row(cid, eid, league="nba", sport="basketball", t=T0, prov="espn", aa="AAA", ha="HHH"):
    return {"dispatcharr_channel_id": cid, "event_id": eid, "event_provider": prov, "league": league, "sport": sport,
            "away_team": f"Away {cid}", "home_team": f"Home {cid}", "away_team_abbrev": aa, "home_team_abbrev": ha,
            "event_date": sports.datetime.fromtimestamp(t, sports.timezone.utc).isoformat()}


def board(eid, state="in", name="STATUS_IN_PROGRESS", a=10, h=12, period=2, clock="4:12", short="4:12 - 2nd"):
    return {"id": eid, "status": {"displayClock": clock, "period": period,
                                  "type": {"state": state, "name": name, "shortDetail": short}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": str(h), "team": {"abbreviation": "HHH"}},
                {"homeAway": "away", "score": str(a), "team": {"abbreviation": "AAA"}}]}]}


def view(*cids, tvg=None):
    return {"channels": [{"id": c, "number": 5000 + i, "name": f"Ch {c}", "group_id": 1,
                          "tvg_id": (tvg or {}).get(c)} for i, c in enumerate(cids)], "groups": [{"id": 1, "name": "G"}]}


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def run(coro):
    return asyncio.run(coro)


class ParseTest(unittest.TestCase):
    def test_managed_fixture(self):
        rows = sports.parse_managed(MANAGED)
        self.assertEqual(len(rows), len(MANAGED["channels"]))
        r = next(x for x in rows if x["eid"] == "401926231")
        self.assertEqual((r["cid"], r["prov"], r["league"], r["sport"], r["aa"], r["ha"]),
                         (56104, "espn", "mens-college-basketball", "basketball", "DEN", "UTSA"))
        self.assertEqual(r["t"], int(sports.datetime(2026, 12, 11, 17, tzinfo=sports.timezone.utc).timestamp()))
        self.assertIn("tsdb", {x["prov"] for x in rows})

    def test_managed_bad_rows_skipped(self):
        bad = {"channels": [{"dispatcharr_channel_id": "x", "event_id": "1"}, {"dispatcharr_channel_id": 1},
                            {**row(2, "9"), "deleted_at": "2026-01-01"}, 7, row(3, "10")]}
        self.assertEqual([r["cid"] for r in sports.parse_managed(bad)], [3])
        self.assertEqual(sports.parse_managed(None), [])
        self.assertEqual(sports.parse_managed({"channels": "nope"}), [])

    def test_espn_ncaam_states(self):
        got = sports.parse_scoreboard(NCAAM, "mens-college-basketball", "basketball")
        self.assertEqual(len(got), len(NCAAM["events"]))
        g = got["401906856"]  # in progress, 2nd half
        self.assertEqual((g["st"], g["as"], g["hs"], g["aa"], g["ha"], g["clk"]), ("in", 41, 53, "TENN", "PUR", "H2 13:53"))
        self.assertTrue(g["late"])  # men's college: halves, 2nd = last
        self.assertFalse(g["close"])  # 12 apart
        sts = {v["st"] for v in got.values()}
        self.assertEqual(sts, {"in", "post", "pre"})
        self.assertTrue(any(v["clk"] == "HT" for v in got.values()))
        fin = [v for v in got.values() if v["st"] == "post"]
        self.assertTrue(fin and all(v["clk"].startswith("Final") and v["as"] is not None for v in fin))
        self.assertTrue(all(v["as"] is None and v["clk"] == "" for v in got.values() if v["st"] == "pre"))

    def test_espn_nba_half_nhl_periods(self):
        n = list(sports.parse_scoreboard(NBA, "nba", "basketball").values())
        self.assertEqual(n[0]["clk"], "HT")
        h = [v for v in sports.parse_scoreboard(NHL, "nhl", "hockey").values() if v["st"] == "in"]
        self.assertTrue(h and all(v["clk"].startswith(("P", "OT", "End", "2OT")) or v["clk"] for v in h))
        self.assertTrue(any(v["clk"][:2] in ("P1", "P2", "P3", "OT") or v["clk"].startswith("End") for v in h))

    def test_postponed_and_formats(self):
        js = {"events": [board("1", "post", "STATUS_POSTPONED", short="Postponed"),
                         board("2", "in", "STATUS_IN_PROGRESS", 3, 3, 5, "1:02"),
                         board("3", "in", "STATUS_END_PERIOD", 50, 49, 3, "0:00", "End of 3rd"),
                         board("4", "in", "STATUS_IN_PROGRESS", 1, 0, 2, "67'"),
                         board("5", "post", "STATUS_FINAL", 99, 98, 5, "0:00", "Final/OT")]}
        b = sports.parse_scoreboard(js, "nba", "basketball")
        self.assertEqual((b["1"]["st"], b["1"]["clk"], b["1"]["as"], b["1"]["hs"]), ("post", "Postponed", None, None))
        self.assertEqual(b["2"]["clk"], "OT 1:02")
        self.assertTrue(b["2"]["close"] and b["2"]["late"])
        self.assertEqual(b["3"]["clk"], "End of 3rd")
        self.assertEqual(b["5"]["clk"], "Final/OT")
        self.assertEqual(sports.parse_scoreboard(js, "eng.1", "soccer")["4"]["clk"], "67'")
        self.assertEqual(sports.parse_scoreboard(js, "nfl", "football")["2"]["clk"], "OT 1:02")

    def test_garbage_fails_soft(self):
        for js in (None, {}, {"events": None}, {"events": [1, {"id": 1}, {"id": 2, "competitions": []}]}):
            self.assertEqual(sports.parse_scoreboard(js, "nba", "basketball"), {})

    def test_paths_labels(self):
        r = lambda lg, sp, prov="espn": {"league": lg, "sport": sp, "prov": prov}
        self.assertEqual(sports.path_of(r("nba", "basketball")), "basketball/nba")
        self.assertEqual(sports.path_of(r("college-softball", "softball")), "baseball/college-softball")
        self.assertEqual(sports.path_of(r("eng.1", "soccer")), "soccer/eng.1")
        self.assertEqual(sports.path_of(r("nrl", "rugby")), "rugby-league/3")
        self.assertEqual(sports.path_of(r("womens-college-field-hockey", "field hockey")),
                         "field-hockey/womens-college-field-hockey")
        self.assertEqual(sports.label("mens-college-basketball"), "NCAAM")
        self.assertEqual(sports.label("ahl"), "AHL")
        self.assertFalse(sports.scorable(r("boxing", "boxing", "tsdb")))
        self.assertFalse(sports.scorable(r("ufc", "mma")))
        self.assertTrue(sports.scorable(r("nhl", "hockey")))

    def test_follow_pref(self):
        ok = ["espn:nba:BOS", "espn:mens-college-basketball:UTSA", "espn:eng.1:MAN", "espn:nba:BOS"]
        self.assertEqual(sports.clean_follow(ok), ok[:3])
        for bad in ("x", ["nba:BOS"], ["espn:nba:BO S"], ["ESPN:nba:BOS"], [1], ["espn:nba:" + "X" * 13],
                    ["espn:nba:A"] * 0 + [f"espn:nba:T{i}" for i in range(51)]):
            self.assertIsNone(sports.clean_follow(bad), bad)
        self.assertEqual(profiles.clean_prefs({"sportsFollow": ["espn:nba:BOS"]}), {"sportsFollow": ["espn:nba:BOS"]})
        self.assertIsNone(profiles.clean_prefs({"sportsFollow": ["bad"]}))


class ImportTest(unittest.TestCase):
    def test_imports_either_order(self):
        for first in ("zapp.sports", "zapp.profiles"):
            r = subprocess.run([sys.executable, "-c", f"import {first}; import zapp.main"], capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr.decode()[-300:])


class CoreTest(unittest.TestCase):
    def mk(self, rows, clock=None):
        self.clk = clock or Clock()
        self.http = FakeHttp({"channels": rows})
        s = sports.Sports(http=self.http, clock=self.clk, url=TA)
        s.poll = 0
        run(s.load_map())
        return s

    def test_phases_and_window(self):
        s = self.mk([row(1, "e1", t=T0 + 1000), row(2, "e2", t=T0 + 4000), row(3, "e3", t=T0 - 600),
                     row(4, "e4", "boxing", "boxing", T0 - 600, "tsdb"), row(5, "e5", t=T0 - 20 * 3600)])
        ev = s.build(view(1, 2, 3, 4, 5), T0)
        by = {e["cid"]: e for e in ev}
        self.assertEqual(set(by), {1, 3, 4})  # 2 too far ahead, 5 long over
        self.assertEqual(by[1]["st"], "pre")
        self.assertEqual(by[3]["st"], "in")  # FALLBACK: started, no API status yet -> by the clock
        self.assertTrue(by[3]["est"])
        self.assertFalse(by[1]["est"])
        self.assertEqual(by[4]["st"], "in")  # no score source: by the clock
        self.assertEqual(ev[-1]["cid"], 1)  # live first, upcoming last
        self.assertEqual(by[1]["ka"], "espn:nba:AAA")
        self.assertFalse(s.window(s.rows[0], T0))  # 1000 s ahead: PRE is 900
        self.assertTrue(s.window(s.rows[0], T0 + 200))
        self.assertFalse(s.window(s.rows[1], T0))
        self.assertFalse(s.window(s.rows[0], T0 - 2000))

    def test_final_keeps_30_min(self):
        s = self.mk([row(1, "e1", t=T0 - 3600)])
        s.merge("nba", {"e1": sports.parse_scoreboard({"events": [board("e1", "post", "STATUS_FINAL", 90, 91,
                                                                            4, "0:00", "Final")]})["e1"]}, T0)
        e = s.build(view(1), T0)[0]
        self.assertEqual((e["st"], e["as"], e["hs"], e["clk"], e["fin"]), ("post", 90, 91, "Final", T0))
        self.assertEqual(s.build(view(1), T0 + sports.KEEP - 1)[0]["st"], "post")
        self.assertEqual(s.build(view(1), T0 + sports.KEEP + 1), [])
        self.assertFalse(s.window(s.rows[0], T0 + sports.KEEP + 1))  # no more polling either

    def test_old_final_not_fresh(self):
        s = self.mk([row(1, "e1", t=T0 - 8 * 3600)])  # still in window (AFTER), long over
        s.merge("nba", sports.parse_scoreboard({"events": [board("e1", "post", "STATUS_FINAL", short="Final")]},
                                               "nba", "basketball"), T0)
        self.assertEqual(s.build(view(1), T0), [])
        self.assertFalse(s.window(s.rows[0], T0))

    def test_sort_close_first(self):
        s = self.mk([row(1, "a", t=T0 - 600), row(2, "b", t=T0 - 900), row(3, "c", t=T0 + 600)])
        s.merge("nba", sports.parse_scoreboard({"events": [board("a", a=50, h=70), board("b", a=60, h=61)]},
                                               "nba", "basketball"), T0)
        ev = s.build(view(1, 2, 3), T0)
        self.assertEqual([e["cid"] for e in ev], [2, 1, 3])
        self.assertTrue(ev[0]["close"])
        self.assertEqual(ev[2]["clk"], "")

    def test_one_loop_many_clients_lease(self):
        s = self.mk([row(1, "e1", t=T0 - 600), row(2, "e2", "nhl", "hockey", T0 - 600)])
        self.http.boards["basketball/nba"] = {"events": [board("e1")]}
        self.http.boards["hockey/nhl"] = {"events": [board("e2", period=2)]}

        async def go():
            s.poll = 0.01
            for _ in range(20):  # 20 clients ask at once
                s.touch()
            t1 = s._loop
            for _ in range(5):
                s.touch()
            self.assertIs(s._loop, t1)
            await asyncio.sleep(0.05)
            self.assertTrue(s.running())
            self.clk.t += sports.LEASE + 1  # lease over: the loop ends by itself
            await asyncio.wait_for(t1, 1)
            self.assertFalse(s.running())
        self.http.calls.clear()
        run(go())
        urls = [u for u, _ in self.http.calls]
        self.assertTrue(urls)
        n_nba = sum(u.endswith("basketball/nba/scoreboard") for u in urls)
        n_nhl = sum(u.endswith("hockey/nhl/scoreboard") for u in urls)
        self.assertEqual(n_nba, n_nhl)  # one call per league per round, rounds shared by every client
        self.assertLessEqual(self.http.peak, sports.CONC)
        self.assertEqual(s.build(view(1), self.clk.t - sports.LEASE - 1)[0]["as"], 10)

    def test_no_loop_without_tracked_event(self):
        s = self.mk([row(1, "e1", "boxing", "boxing", T0 - 60, "zz"), row(2, "e2", t=T0 + 7200)])

        async def go():
            s.touch()
            self.assertFalse(s.running())
        run(go())
        self.assertEqual(len(self.http.calls), 1)  # the map read only

    def test_ncaa_groups_stop_when_found(self):
        lg = "mens-college-basketball"
        s = self.mk([row(1, "401906856", lg, t=T0 - 600)])
        self.http.boards["basketball/" + lg] = {"50": NCAAM, "51": {"events": []}}
        self.http.calls.clear()
        self.assertTrue(run(s.tick()))
        gs = [p.get("groups") for _, p in self.http.calls]
        self.assertEqual(gs, ["50"])
        self.assertTrue(all(p.get("dates") == sports.espn_date(T0 - 600) for _, p in self.http.calls))
        self.assertEqual(s.build(view(1), T0)[0]["clk"], "H2 13:53")
        # an event only group 51 has: 50 then 51, then 51 first next time
        s2 = self.mk([row(1, "x9", lg, t=T0 - 600)])
        self.http.boards["basketball/" + lg] = {"50": {"events": []}, "51": {"events": [board("x9")]}}
        self.http.calls.clear()
        run(s2.tick())
        run(s2.tick())
        self.assertEqual([p.get("groups") for _, p in self.http.calls], ["50", "51", "51"])

    def test_rev_only_on_change_and_backoff(self):
        s = self.mk([row(1, "e1", t=T0 - 600)])
        s.poll = 30
        self.http.boards["basketball/nba"] = {"events": [board("e1")]}
        r0 = s.rev
        run(s.tick())
        self.assertEqual(s.rev, r0 + 1)
        run(s.tick())
        self.assertEqual(s.rev, r0 + 1)  # same scores: no bump
        self.http.fail.add("basketball/nba")
        self.http.calls.clear()
        run(s.tick())
        run(s.tick())  # inside backoff: no call
        self.assertEqual(len(self.http.calls), 1)
        self.assertEqual(s.build(view(1), T0)[0]["as"], 10)  # last good score kept
        self.clk.t += sports.BACKOFF_MAX + 1
        self.http.fail.clear()
        run(s.tick())
        self.assertNotIn("basketball/nba", s.fails)

    def test_teamarr_down_fallback_and_stale_map(self):
        clk = Clock()
        http = FakeHttp()
        http.fail.add("teamarr")
        s = sports.Sports(http=http, clock=clk, url=TA)
        self.assertFalse(run(s.load_map()))
        ev = s.build(view(1, 2, tvg={1: "teamarr-event-123"}), T0)
        self.assertEqual([(e["cid"], e["st"], e["as"]) for e in ev], [(1, "", None)])
        http.fail.clear()
        self.assertTrue(run(s.load_map()))
        http.fail.add("teamarr")
        self.assertFalse(run(s.load_map()))
        self.assertIsNotNone(s.rows)  # stale map kept
        self.assertTrue(s.teams())

    def test_kick_due_rules(self):
        s = self.mk([row(1, "e1")])
        chans_a, chans_b = {"channels": []}, {"channels": []}

        async def go():
            n = len(self.http.calls)
            s.kick(chans_a)
            await asyncio.sleep(0)
            self.assertEqual(len(self.http.calls), n)  # fresh map, first sight of a list: no read
            self.clk.t += sports.MAP_MIN + 1
            s.kick(chans_b)  # channel list changed: read again
            await s._map_task
            self.assertEqual(len(self.http.calls), n + 1)
            s.kick(chans_b)
            await asyncio.sleep(0)
            self.assertEqual(len(self.http.calls), n + 1)
            self.clk.t += sports.MAP_TTL + 1
            s.kick(chans_b)
            await s._map_task
            self.assertEqual(len(self.http.calls), n + 2)
        run(go())

    def test_teams(self):
        s = self.mk(MANAGED["channels"])
        t = s.teams()
        self.assertIn({"k": "espn:mens-college-basketball:UTSA", "n": "UTSA Roadrunners", "lg": "NCAAM"}, t)
        self.assertEqual(t, sorted(t, key=lambda x: (x["lg"], x["n"].casefold())))


def _kids(kid_pid):
    k = Kids.__new__(Kids)
    k.cfg, k.allow, k.ranks = {}, {}, {}
    k._put(kid_pid, {"groups": [1], "mcap": None, "tcap": None})
    return k


def _ident(app):
    async def mw(scope, receive, send):
        if scope["type"] == "http":
            h = {k.decode(): v.decode() for k, v in scope["headers"]}
            scope.setdefault("state", {})["profile"] = int(h.get("x-pid", 1))
        return await app(scope, receive, send)
    return mw


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        app = Starlette(routes=[Route(p, f, methods=m) for p, f, m in sports.ROUTES]
                        + [Route("/api/sync", main.sync_status, methods=["GET", "POST"])])
        s = app.state
        self.data = {"channels": [{"id": 1, "number": 5001, "name": "Game A", "group_id": 1, "tvg_id": None},
                                  {"id": 2, "number": 5002, "name": "Game B", "group_id": 2, "tvg_id": None},
                                  {"id": 3, "number": 12, "name": "News", "group_id": 1, "tvg_id": None}],
                     "groups": [{"id": 1, "name": "Kid OK"}, {"id": 2, "name": "Sports"}]}

        async def get():
            return self.data
        s.channels = SimpleNamespace(data=self.data, get=get)
        s.kids = _kids(3)
        s.hidden = Hidden(self.conn)
        s.hidden.kids = s.kids
        s.sync = SimpleNamespace(status=lambda: {"on": False})
        s.dwatch = SimpleNamespace(status=lambda: {"rev": 0})
        self.clk = Clock()
        self.http = FakeHttp({"channels": [row(1, "e1", t=T0 - 600), row(2, "e2", t=T0 - 300)]})
        self.http.boards["basketball/nba"] = {"events": [board("e1"), board("e2", a=5, h=40)]}
        s.sports = self.sp = sports.Sports(s.channels, s.hidden, http=self.http, clock=self.clk, url=TA)
        self.sp.poll = 3600  # one round per test unless ticked by hand
        self.c = TestClient(_ident(app))
        self.c.__enter__()

    def tearDown(self):
        self.c.__exit__(None, None, None)
        self.conn.close()
        self.tmp.cleanup()

    def settle(self):
        self.c.portal.call(asyncio.sleep, 0.05)

    def test_sync_sp_and_lease(self):
        r = self.c.get("/api/sync").json()
        self.assertNotIn("sp", r)  # map not read yet: the first poll starts the read (background)
        self.settle()
        r = self.c.get("/api/sync").json()
        self.assertIn("sp", r)
        self.assertFalse(self.sp.running())  # no ?sp=1: no lease, no loop
        self.assertEqual(self.sp.lease, 0)
        r2 = self.c.get("/api/sync?sp=1").json()
        self.assertTrue(self.sp.lease > T0)
        self.settle()
        r3 = self.c.get("/api/sync").json()
        self.assertNotEqual(r3["sp"], r2["sp"])  # scores came in: new tag rides the status poll

    def test_no_sp_without_events(self):
        self.http.managed = {"channels": [row(1, "e1", t=T0 + 86400)]}
        self.c.get("/api/sync")
        self.settle()
        self.assertNotIn("sp", self.c.get("/api/sync?sp=1").json())
        self.assertFalse(self.sp.running())

    def test_now_etag_304(self):
        first = self.c.get("/api/sports/now")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["ev"], [])  # map read starts in the background
        self.settle()  # map arrives while the lease is alive: the loop starts by itself, one round
        r = self.c.get("/api/sports/now")
        b = r.json()
        self.assertTrue(b["ok"])
        self.assertEqual([e["cid"] for e in b["ev"]], [1, 2])  # both in, close (2 apart) first
        self.assertEqual((b["ev"][0]["as"], b["ev"][0]["hs"], b["ev"][0]["st"]), (10, 12, "in"))
        et = r.headers["etag"]
        self.assertEqual(et, f'"sp{b["rev"]}"')
        r2 = self.c.get("/api/sports/now", headers={"If-None-Match": et})
        self.assertEqual(r2.status_code, 304)
        self.assertEqual(self.c.get("/api/sync").json()["sp"], b["rev"])

    def test_kid_filter(self):
        self.c.get("/api/sports/now")
        self.settle()
        b = self.c.get("/api/sports/now", headers={"x-pid": "3"}).json()
        self.assertEqual([e["cid"] for e in b["ev"]], [1])  # only the kid-allowed group
        self.assertEqual(self.c.get("/api/sports/teams", headers={"x-pid": "3"}).json(), {"teams": []})
        self.assertTrue(self.c.get("/api/sports/teams").json()["teams"])
        self.data["channels"][0]["group_id"] = 2  # kid sees no event channel: no sp for the kid
        self.sp._memo.clear()
        self.sp.hidden.memo.clear()
        self.assertNotIn("sp", self.c.get("/api/sync", headers={"x-pid": "3"}).json())

    def test_sync_without_sports_state(self):
        del self.c  # app without app.state.sports (older tests' apps): no sp, no error
        app = Starlette(routes=[Route("/api/sync", main.sync_status)])
        app.state.sync = SimpleNamespace(status=lambda: {"on": False})
        app.state.dwatch = SimpleNamespace(status=lambda: {"rev": 0})
        with TestClient(_ident(app)) as c:
            self.assertNotIn("sp", c.get("/api/sync?sp=1").json())
        self.c = TestClient(_ident(Starlette()))
        self.c.__enter__()


if __name__ == "__main__":
    unittest.main()


class BoxingLive(unittest.TestCase):
    """1.3.2.5-dev3: an unscored fight card stays in Live now for Teamarr's block length (5 h), not 3 h."""

    def tearDown(self):
        sports.TDUR.clear()

    def test_parse_durations(self):
        d = sports.parse_durations({"default": 3.0, "boxing": 5.0, "golf": "6", "bad": "x", "huge": 40})
        self.assertEqual(d, {"boxing": 18000.0, "golf": 21600.0})
        self.assertEqual(sports.parse_durations(None), {})

    def test_boxing_live_past_three_hours(self):
        r = row(1, "2646698", "boxing", "boxing", T0, "tsdb", "", "")
        s = sports.Sports(http=FakeHttp({"channels": [r]}), clock=lambda: T0 + 3 * 3600 + 1200, url=TA)
        run(s.load_map())
        ev = s.build(view(1), T0 + 3 * 3600 + 1200)
        self.assertEqual([e["st"] for e in ev], ["in"])
        self.assertEqual(ev[0]["pg"], 65)  # 3h20 of 5h -> late stripe (orange)
        self.assertEqual(s.build(view(1), T0 + 5 * 3600 + 60), [])

    def test_teamarr_duration_wins_when_longer(self):
        http = FakeHttp({"channels": [row(1, "e", "boxing", "boxing", T0, "tsdb", "", "")]})
        http.durs = {"boxing": 7.0}
        s = sports.Sports(http=http, clock=lambda: T0, url=TA)
        run(s.load_map())
        self.assertEqual(sports.TDUR.get("boxing"), 7 * 3600)
        self.assertEqual([e["st"] for e in s.build(view(1), T0 + 6 * 3600)], ["in"])
        run(s.load_map())
        self.assertEqual(http.dur_calls, 1)  # hourly, not per map read


def card(eid, state, bouts):
    """ESPN MMA event: bouts = [(state, period, clock)], main event last."""
    return {"id": eid, "status": {"type": {"state": state, "name": "STATUS_" + state.upper()}},
            "competitions": [{"status": {"period": p, "displayClock": c, "type": {"state": b}},
                              "competitors": [{"order": 1}, {"order": 2}]} for b, p, c in bouts]}


def tsdb_ev(status="", result="", postponed="no", hs=None, as_=None):
    return {"events": [{"idEvent": "2646698", "strStatus": status, "strResult": result, "strPostponed": postponed,
                        "intHomeScore": hs, "intAwayScore": as_}]}


class ApiStatus(unittest.TestCase):
    """1.3.2.5-dev4: live / finished from the API; the clock only as fallback (est)."""

    def tearDown(self):
        sports.TDUR.clear()

    def mk(self, rows, t=T0):
        self.clk = Clock(t)
        self.http = FakeHttp({"channels": rows})
        s = sports.Sports(http=self.http, clock=self.clk, url=TA)
        run(s.load_map())
        return s

    def test_parse_card_round_and_progress(self):
        js = {"events": [card("u1", "in", [("post", 3, "5:00"), ("post", 1, "2:10"), ("in", 2, "3:14"),
                                           ("pre", 0, "0:00")]),
                         card("u2", "post", [("post", 3, "5:00")]), card("u3", "pre", [("pre", 0, "")])]}
        got = sports.parse_scoreboard(js, "ufc", "mma")
        self.assertEqual((got["u1"]["st"], got["u1"]["clk"], got["u1"]["pg"], got["u1"]["late"]),
                         ("in", "R2 3:14", 50, False))
        self.assertEqual((got["u2"]["st"], got["u2"]["clk"]), ("post", "Final"))
        self.assertEqual(got["u3"]["st"], "pre")
        main_on = sports.parse_card({"events": [card("u4", "in", [("post", 3, ""), ("in", 5, "1:00")])]})["u4"]
        self.assertTrue(main_on["late"])
        self.assertEqual(sports.parse_card({"events": [{"id": 1}, "x"]}), {"1": {
            "as": None, "hs": None, "st": "", "clk": "", "late": False, "close": False, "pg": None, "aa": "", "ha": ""}})

    def test_parse_tsdb(self):
        self.assertIsNone(sports.parse_tsdb(tsdb_ev()))  # boxing today: nothing -> clock
        self.assertIsNone(sports.parse_tsdb(tsdb_ev("Not Started")))  # pre is no proof
        self.assertEqual(sports.parse_tsdb(tsdb_ev("", "Paul wins by KO R3"))["st"], "post")
        self.assertEqual(sports.parse_tsdb(tsdb_ev("Match Finished"))["clk"], "Final")
        self.assertEqual(sports.parse_tsdb(tsdb_ev(postponed="yes"))["clk"], "Postponed")
        live = sports.parse_tsdb(tsdb_ev("2H", hs="2", as_="1"), scored=True)
        self.assertEqual((live["st"], live["clk"], live["as"], live["hs"]), ("in", "2H", 1, 2))
        self.assertEqual(sports.parse_tsdb(tsdb_ev("67'"))["st"], "in")
        self.assertIsNone(sports.parse_tsdb({"events": None}))
        self.assertIsNone(sports.parse_tsdb("garbage"))

    def test_mma_from_espn_not_clock(self):
        s = self.mk([row(1, "u1", "ufc", "mma", T0 - 600, "espn", "", ""),
                     row(2, "u1-prelims", "ufc", "mma", T0 - 600, "espn", "", "")])
        self.http.boards["mma/ufc"] = {"events": [card("u1", "in", [("post", 3, ""), ("in", 1, "4:00"),
                                                                   ("pre", 0, "")])]}
        self.assertTrue(run(s.tick()))
        by = {e["cid"]: e for e in s.build(view(1, 2), T0)}
        self.assertEqual((by[1]["st"], by[1]["clk"], by[1]["est"], by[1]["pg"]), ("in", "R1 4:00", False, 30))
        self.assertEqual(by[2]["st"], "in")  # card part follows its event
        # ESPN says final: gone after KEEP, well before the 5 h guess
        self.http.boards["mma/ufc"] = {"events": [card("u1", "post", [("post", 3, "")])]}
        self.clk.t += 3600
        run(s.tick())
        self.assertEqual(s.build(view(1), self.clk.t)[0]["st"], "post")
        self.assertEqual(s.build(view(1), self.clk.t + sports.KEEP + 1), [])

    def test_live_past_guess_kept_while_api_says_in(self):
        s = self.mk([row(1, "e1", t=T0 - 600)])
        self.http.boards["basketball/nba"] = {"events": [board("e1")]}
        run(s.tick())
        late = T0 + 9 * 3600  # far past start + length + AFTER
        self.assertTrue(s.window(s.rows[0], late))
        self.assertEqual(s.build(view(1), late)[0]["st"], "in")

    def test_espn_pre_late_start_not_live(self):
        s = self.mk([row(1, "e1", t=T0 - 900)])
        self.http.boards["basketball/nba"] = {"events": [board("e1", "pre", "STATUS_SCHEDULED")]}
        run(s.tick())
        e = s.build(view(1), T0)[0]
        self.assertEqual((e["st"], e["est"]), ("pre", False))

    def test_boxing_tsdb_status_and_rate(self):
        s = self.mk([row(1, "2646698", "boxing", "boxing", T0 - 3600, "tsdb", "", ""),
                     row(2, "2646698-prelims", "boxing", "boxing", T0 - 3600, "tsdb", "", "")])
        self.http.tsdb["2646698"] = tsdb_ev()
        self.http.calls.clear()
        run(s.tick())
        run(s.tick())  # inside TSDB_POLL: no second call
        self.assertEqual(sum(u.endswith("lookupevent.php") for u, _ in self.http.calls), 1)  # one per event, not per part
        e = s.build(view(1), T0)[0]
        self.assertEqual((e["st"], e["est"]), ("in", True))  # TSDB has no status: clock fallback
        self.http.tsdb["2646698"] = tsdb_ev("", "Paul W KO 3")
        self.clk.t += sports.TSDB_POLL
        run(s.tick())
        self.assertEqual([e["st"] for e in s.build(view(1, 2), self.clk.t)], ["post", "post"])
        self.assertEqual(s.build(view(1), self.clk.t + sports.KEEP + 1), [])

    def test_tsdb_down_falls_back_to_clock(self):
        s = self.mk([row(1, "2646698", "boxing", "boxing", T0 - 600, "tsdb", "", "")])
        self.http.fail.add("tsdb")
        run(s.tick())
        self.assertIn("tsdb:2646698", s.fails)
        self.assertEqual(s.build(view(1), T0)[0]["st"], "in")
