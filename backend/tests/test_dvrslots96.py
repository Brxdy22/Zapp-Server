"""0.6-dev96 DVR stage S2 (dvrslots.py): slot guard core, dry run. Shared channel = free, full account = conflict,
overlap counting (once per channel, already-streaming ones not twice), Dispatcharr's own stream choice, unknown
account, dvrSlots clamp, T-90 s watchdog decision with a fake clock + fake dvr list (logged, kept, never twice),
nothing scheduled = no Dispatcharr calls past the recordings list, kids 403 on both routes, predictor perf. No
network; account ids only."""
import asyncio
import json
import sqlite3
import time
import unittest
from types import SimpleNamespace

from zapp import dvrslots, main, settings
from zapp.settings import Settings, clean

import test_kids as tk

NOW = 1_800_000_000
A, B, C = 5, 21, 32  # account ids (test dvrSlots map; dev105: the shipped default is {})
SLOTS = {"5": 2, "21": 2, "32": 2}


def row(i, ch, start, end, status="scheduled", title=None):
    return {"id": i, "ch": ch, "title": title or f"Show {i}", "start": start, "end": end, "status": status}


def P(ch, rows=(), chacct=None, uuids=None, live=None, zapp=(), vod=None, real=None, dl=None, rid=None,
      accts=None, start=NOW, end=NOW + 3600):
    chacct = chacct or {}
    return dvrslots.predict(ch, start, end, accts if accts is not None else chacct.get(ch, []), list(rows), chacct,
                            uuids or {}, live or {}, set(zapp), vod or {}, {A: 2, B: 2, C: 2} if real is None else real,
                            dl or {}, rid)


class Predict(unittest.TestCase):
    def test_shared_channel_is_free(self):
        # account A full (2 channels), but the channel to record already streams: shares the upstream
        v = P(1, chacct={1: [A]}, uuids={1: "u1"}, live={"u1": A, "u2": A})
        self.assertEqual((v["ok"], v["shared"], v["reason"], v["account"]), (True, True, "shared", A))
        v = P(1, chacct={1: [A]}, uuids={1: "u1"}, live={"u2": A, "u3": A}, zapp={"u1"})  # Zapp job only
        self.assertTrue(v["ok"] and v["shared"])

    def test_full_account_conflict(self):
        v = P(1, chacct={1: [A]}, uuids={1: "u1"}, live={"u2": A, "u3": A})
        self.assertEqual((v["ok"], v["reason"], v["used"], v["limit"], v["account"]), (False, "account full", 2, 2, A))
        self.assertEqual(sorted(v["holders"]), ["u2", "u3"])
        v = P(1, chacct={1: [A]}, uuids={1: "u1"}, live={"u2": A, "u3": B})
        self.assertEqual((v["ok"], v["reason"], v["used"]), (True, "free slot", 1))
        v = P(1, chacct={1: [B]}, live={"u2": B}, vod={B: 1})  # a VOD connection holds a slot too
        self.assertFalse(v["ok"])

    def test_overlap_counting(self):
        rows = [row(10, 2, NOW - 600, NOW + 600), row(11, 2, NOW + 1800, NOW + 2400),  # same other channel: 1 slot
                row(12, 3, NOW + 3600, NOW + 4000),  # touches the end only: no overlap
                row(13, 4, NOW, NOW + 60, "completed"),  # finished: ignored
                row(14, 1, NOW, NOW + 3600),  # same channel: shares
                row(15, 6, NOW + 100, NOW + 200)]  # account B: not ours
        chacct = {1: [A], 2: [A], 3: [A], 4: [A], 6: [B]}
        v = P(1, rows, chacct)
        self.assertEqual((v["used"], v["overlaps"], v["ok"]), (1, [10, 11], True))
        v = P(1, rows + [row(16, 7, NOW + 10, NOW + 20)], {**chacct, 7: [A]})
        self.assertEqual((v["used"], v["overlaps"], v["ok"], v["reason"]), (2, [10, 11, 16], False, "account full"))
        # a recording that already streams (status recording, its channel in live) counts once, not twice
        rows2 = [row(20, 2, NOW - 60, NOW + 600, "recording")]
        v = P(1, rows2, {1: [A], 2: [A]}, uuids={2: "u2"}, live={"u2": A})
        self.assertEqual((v["used"], v["overlaps"]), (1, []))
        # the recording itself (rid) never counts against itself
        v = P(2, [row(30, 2, NOW, NOW + 3600)], {2: [A]}, rid=30)
        self.assertEqual(v["used"], 0)

    def test_dispatcharr_stream_choice(self):
        # channel streams on B then A; B full by Dispatcharr's max_streams 2 -> Dispatcharr goes to A
        v = P(1, chacct={1: [B, A]}, live={"x": B, "y": B}, dl={B: 2})
        self.assertEqual((v["account"], v["ok"]), (A, True))
        # A first with Dispatcharr max_streams 0 (unlimited): Dispatcharr stays on A even when really full
        v = P(1, chacct={1: [A, B]}, live={"x": A, "y": A}, dl={A: 0, B: 2})
        self.assertEqual((v["account"], v["ok"]), (A, False))

    def test_unknown_account_and_no_limit(self):
        v = P(1)  # no streams known
        self.assertEqual((v["ok"], v["reason"], v["account"]), (True, "unknown account", None))
        v = P(1, chacct={1: [99]}, live={"x": 99, "y": 99, "z": 99})  # not in dvrSlots, Dispatcharr 0
        self.assertEqual((v["ok"], v["reason"], v["limit"]), (True, "no limit known", None))
        v = P(1, chacct={1: [99]}, live={"x": 99}, dl={99: 1})  # Dispatcharr max_streams used when not mapped
        self.assertEqual((v["ok"], v["limit"]), (False, 1))

    def test_limit_clamp_and_settings(self):
        self.assertEqual(settings.DEFAULTS["dvrSlots"], {})  # dev105: no install ids ship
        self.assertIs(settings.DEFAULTS["dvrGuard"], True)
        self.assertEqual(clean({"dvrSlots": {"5": 99, "21": -3, "32": 1}}), {"dvrSlots": {"5": 16, "32": 1}})
        for bad in ({"x": 2}, {"5": 1.5}, {"5": "2"}, [1], {"5": True}):
            self.assertIsNone(clean({"dvrSlots": bad}), bad)
        self.assertIsNone(clean({"dvrGuard": "on"}))
        self.assertEqual(dvrslots.real_slots({"5": 40, "x": 1, "7": 0, "8": True}), {5: 16})
        self.assertEqual(dvrslots.limit_of(5, {5: 3}, {5: 9}), 3)
        self.assertEqual(dvrslots.limit_of(6, {}, {6: 4}), 4)
        self.assertIsNone(dvrslots.limit_of(6, {}, {6: 0}))
        conn = sqlite3.connect(":memory:")
        s = Settings(conn)
        conn.execute("INSERT INTO settings (key, value) VALUES ('dvrSlots', '{\"5\": \"x\"}')")
        self.assertEqual(s.get()["settings"]["dvrSlots"], {})  # bad stored -> default
        s.put({"dvrSlots": {"5": 3}})
        self.assertEqual(s.get()["settings"]["dvrSlots"], {"5": 3})
        conn.close()

    def test_perf_200_rows(self):
        rows = [row(i, 1000 + i % 40, NOW - 3600 + i * 60, NOW + i * 60) for i in range(200)]
        chacct = {1000 + j: [(A, B, C)[j % 3]] for j in range(40)}
        chacct[1] = [A]
        live = {f"u{j}": A for j in range(1)}
        t = time.perf_counter()
        for _ in range(20):
            P(1, rows, chacct, live=live)
        ms = (time.perf_counter() - t) * 1000 / 20
        self.assertLess(ms, 5, ms)


class FakeDc:
    def __init__(self, chans=None, status=None):
        self.chans = chans or {}
        self.status = status or {"channels": []}
        self.paths = []

    async def get_json(self, path, **kw):
        self.paths.append(path)
        if path == "/proxy/vod/stats/":
            return {"vod_connections": []}
        if path.startswith("/api/channels/channels/"):
            cid = int(path.rstrip("/").rsplit("/", 1)[1])
            assert kw.get("params") == {"include_streams": "true"}
            return self.chans[cid]
        raise AssertionError(path)

    async def get(self, path, **kw):
        self.paths.append(path)
        assert path == "/proxy/ts/status"
        return SimpleNamespace(status_code=200, json=lambda: self.status)


class FakeDvr:
    def __init__(self, rows):
        self.rows = None
        self._rows = rows
        self.calls = 0

    async def list(self):
        self.calls += 1
        self.rows = self._rows
        return self.rows


class FakeSettings:
    def __init__(self, **kw):
        self.s = {**settings.DEFAULTS, "dvrSlots": SLOTS, **kw}

    def get(self):
        return {"settings": self.s}


def chan(uuid, name, *accts):
    return {"uuid": uuid, "name": name, "streams": [{"id": 900 + i, "m3u_account": a} for i, a in enumerate(accts)]}


def guard(rows, chans=None, status=None, jobs=None, **kw):
    dc = FakeDc(chans, status)
    dv = FakeDvr(rows)
    src = SimpleNamespace(p2a={51: A, 52: B}, limits={A: 0, B: 2}, limit=lambda a: None)
    live = SimpleNamespace(jobs=jobs or {})
    return dvrslots.Guard(dc, dv, live, src, FakeSettings(**kw)), dc, dv


class Watchdog(unittest.TestCase):
    def test_decision_at_t90(self):
        start = NOW + 300
        rows = [row(1, 10, start, start + 1800, title="Match")]
        chans = {10: chan("u10", "Sports One", A)}
        status = {"channels": [{"channel_id": "u20", "m3u_profile_id": 51, "channel_name": "News"},
                               {"channel_id": "u30", "m3u_profile_id": 51, "channel_name": "Movies"}]}
        g, dc, dv = guard(rows, chans, status, dvrGuard=False)  # dev97: off = this S2 dry run (on: asks / defers)
        with self.assertLogs("zapp.dvrslots", "INFO") as lg:
            w = asyncio.run(g.tick(NOW))  # T-300: nothing due; wakes again in <= 30 s
            self.assertEqual(w, dvrslots.IDLE)
            self.assertEqual(dc.paths, [])  # only the (fake) recordings list read
            self.assertEqual(asyncio.run(g.tick(start - 100)), 10)  # sleeps exactly to T-90
            self.assertEqual(len(g.decisions), 0)
            asyncio.run(g.tick(start - 90))
            d = g.decisions[-1]
            self.assertEqual((d["id"], d["decision"], d["ok"], d["account"], d["used"], d["limit"]),
                             (1, "ask", False, A, 2, 2))
            self.assertEqual(sorted(d["viewers"]), ["Movies", "News"])
            self.assertIn("would ask viewers on", d["text"])
            asyncio.run(g.tick(start - 60))  # never twice for the same start
            self.assertEqual(len(g.decisions), 1)
        self.assertTrue(any("dry run" in m and "would ask viewers on" in m for m in lg.output))
        self.assertNotIn("PATCH", json.dumps(list(g.decisions)))
        for p in dc.paths:  # reads only
            self.assertTrue(p in ("/proxy/ts/status", "/proxy/vod/stats/") or p.startswith("/api/channels/channels/"))

    def test_shared_allows_and_moved_start_decides_again(self):
        start = NOW + 90
        rows = [row(1, 10, start, start + 600)]
        status = {"channels": [{"channel_id": "u10", "m3u_profile_id": 51}, {"channel_id": "u30", "m3u_profile_id": 51}]}
        g, dc, dv = guard(rows, {10: chan("u10", "Sports One", A)}, status)
        asyncio.run(g.tick(NOW))
        self.assertEqual((g.decisions[-1]["decision"], g.decisions[-1]["reason"]), ("allow", "shared"))
        rows[0] = row(1, 10, start + 60, start + 660)  # start moved back (S3 defer): a new decision at its T-90
        g.listed = float("-inf")
        asyncio.run(g.tick(NOW + 60))
        self.assertEqual(len(g.decisions), 2)

    def test_nothing_scheduled_no_dispatcharr_calls(self):
        rows = [row(1, 10, NOW - 7200, NOW - 3600, "completed")]
        g, dc, dv = guard(rows)
        for t in range(0, 600, 30):
            self.assertEqual(asyncio.run(g.tick(NOW + t)), dvrslots.IDLE)
        self.assertEqual(dc.paths, [])
        self.assertLessEqual(dv.calls, 600 // dvrslots.LIST_IDLE + 1)  # recordings list only, sparse

    def test_guard_off(self):
        # dev97: off = dry run (decision logged, nothing asked, nothing moved, no writes)
        g, dc, dv = guard([row(1, 10, NOW + 30, NOW + 600)], {10: chan("u10", "X", A)},
                          {"channels": [{"channel_id": "u20", "m3u_profile_id": 51},
                                        {"channel_id": "u30", "m3u_profile_id": 51}]}, dvrGuard=False)
        asyncio.run(g.tick(NOW))
        self.assertEqual((g.decisions[-1]["decision"], g.asks, g.deferring), ("ask", {}, set()))
        self.assertIn("would ask", g.decisions[-1]["text"])
        for p in dc.paths:
            self.assertTrue(p in ("/proxy/ts/status", "/proxy/vod/stats/") or p.startswith("/api/channels/channels/"))

    def test_check_overlap_and_cache(self):
        rows = [row(1, 11, NOW, NOW + 600), row(2, 12, NOW + 100, NOW + 500)]
        chans = {10: chan("u10", "X", B), 11: chan("u11", "Y", B), 12: chan("u12", "Z", B)}
        g, dc, dv = guard(rows, chans)
        v = asyncio.run(g.check(10, NOW, NOW + 3600))
        self.assertEqual((v["ok"], v["overlaps"], v["account"], v["limit"]), (False, [1, 2], B, 2))
        n = len([p for p in dc.paths if p.startswith("/api/channels/")])
        asyncio.run(g.check(10, NOW, NOW + 3600))
        self.assertEqual(len([p for p in dc.paths if p.startswith("/api/channels/")]), n)  # channel reads cached
        snap = asyncio.run(g.snapshot())
        self.assertEqual({s["account"]: s["limit"] for s in snap["slots"]}, {A: 2, B: 2, C: 2})


class Routes(unittest.TestCase):
    KEYS = tk.Routes.KEYS
    add = tk.Routes.add
    setup_kid = tk.Routes.setup_kid

    def setUp(self):
        tk.Routes.setUp(self)
        g, self.dc, _ = guard([row(1, 10, NOW + 3600, NOW + 7200)], {10: chan("u10", "X", A)})
        main._inner.state.dvrguard = g

    def tearDown(self):
        if hasattr(main._inner.state, "dvrguard"):
            delattr(main._inner.state, "dvrguard")
        tk.Routes.tearDown(self)

    def test_main_ok_and_kid_403(self):
        d = self.c.get("/api/dvr/guard").json()
        self.assertTrue(d["on"])
        self.assertEqual(d["lead"], 90)
        r = self.c.post("/api/dvr/guard/check", json={"ch": 10, "start": NOW, "end": NOW + 600})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["ok"], r.json()["account"]), (True, A))
        for bad in ({}, {"ch": 10, "start": NOW, "end": NOW}, {"ch": "10", "start": NOW, "end": NOW + 1},
                    {"ch": 10, "start": NOW, "end": NOW + 90000}):
            self.assertEqual(self.c.post("/api/dvr/guard/check", json=bad).status_code, 400, bad)
        self.setup_kid()
        h = {"X-Zapp-Profile": str(self.kid)}
        self.assertEqual(self.c.get("/api/dvr/guard", headers=h).status_code, 403)
        self.assertEqual(self.c.post("/api/dvr/guard/check", headers=h,
                                     json={"ch": 10, "start": NOW, "end": NOW + 600}).status_code, 403)


if __name__ == "__main__":
    unittest.main()


class SlotsDefault105(unittest.TestCase):
    def test_dvrslots_default_empty(self):
        """dev105: DEFAULTS dvrSlots = {}: the guard uses Dispatcharr's max_streams (>0), else no limit known."""
        self.assertEqual(settings.DEFAULTS["dvrSlots"], {})
        dc = FakeDc({10: chan("u10", "X", B), 11: chan("u11", "Y", A)})
        src = SimpleNamespace(p2a={51: A, 52: B}, limits={A: 0, B: 2}, limit=lambda a: None)
        g = dvrslots.Guard(dc, FakeDvr([]), SimpleNamespace(jobs={}), src,
                           SimpleNamespace(get=lambda: {"settings": dict(settings.DEFAULTS)}))
        self.assertEqual(g.real(), {})
        v = asyncio.run(g.check(10, NOW, NOW + 600))
        self.assertEqual((v["ok"], v["limit"]), (True, 2))  # Dispatcharr max_streams 2
        v = asyncio.run(g.check(11, NOW, NOW + 600))
        self.assertEqual((v["ok"], v["limit"]), (True, None))  # max_streams 0: no limit known, never blocks


class GuardRetry105(unittest.TestCase):
    def test_check_raising_near_start_retries(self):
        """dev105: check() raising for a due start = retry in RETRY s (not IDLE), until the start passes; one
        warning per minute, no spin."""
        start = NOW + 60
        g, dc, dv = guard([row(1, 10, start, start + 600)], {10: chan("u10", "X", A)})
        calls = []

        async def boom(*a, **k):
            calls.append(1)
            raise RuntimeError("x")

        real = g.check
        g.check = boom
        with self.assertLogs("zapp.dvrslots", "WARNING") as lg:
            self.assertEqual(asyncio.run(g.tick(NOW)), dvrslots.RETRY)
            self.assertEqual(asyncio.run(g.tick(NOW + 3)), dvrslots.RETRY)
            self.assertEqual(asyncio.run(g.tick(NOW + 6)), dvrslots.RETRY)
        self.assertEqual(len([m for m in lg.output if "retrying" in m]), 1)
        self.assertGreaterEqual(dvrslots.RETRY, 2)
        self.assertLessEqual(dvrslots.RETRY, 5)
        g.check = real  # recovered: decided once, normal sleep again
        w = asyncio.run(g.tick(NOW + 9))
        self.assertEqual(len(g.decisions), 1)
        self.assertGreater(w, dvrslots.RETRY)
        g.check = boom
        self.assertGreater(asyncio.run(g.tick(start + 1)), dvrslots.RETRY)  # start passed: nothing due, no retry

    def test_usage_or_list_failure_retries(self):
        start = NOW + 60
        g, dc, dv = guard([row(1, 10, start, start + 600)], {10: chan("u10", "X", A)})

        async def bad():
            raise RuntimeError("x")

        asyncio.run(g.tick(NOW - 600))  # list read once, nothing due
        u = g.usage
        g.usage = bad
        self.assertEqual(asyncio.run(g.tick(NOW)), dvrslots.RETRY)
        g.usage = u
        dv.list = bad
        g.listed = float("-inf")
        self.assertEqual(asyncio.run(g.tick(NOW + 3)), dvrslots.RETRY)  # stale rows still decide; list re-read soon
        self.assertEqual(len(g.decisions), 1)

    def test_defer_failure_retries_move_only(self):
        start = NOW + 60
        rows = [row(1, 10, start, start + 1800)]
        status = {"channels": [{"channel_id": "u20", "m3u_profile_id": 51}, {"channel_id": "u30", "m3u_profile_id": 51}]}
        g, dc, dv = guard(rows, {10: chan("u10", "X", A)}, status)
        n = []

        async def move(rid, new):
            n.append(new)
            if len(n) < 3:
                raise RuntimeError("x")
            return True

        dv.move_start = move
        self.assertEqual(asyncio.run(g.tick(NOW)), dvrslots.RETRY)  # no Zapp viewer: defer, move failed
        self.assertEqual(asyncio.run(g.tick(NOW + 3)), dvrslots.RETRY)
        asyncio.run(g.tick(NOW + 6))
        self.assertEqual(len(n), 3)
        self.assertEqual(len([d for d in g.decisions if d["decision"] == "defer"]), 1)  # noted once
        self.assertEqual(g.retry_defer, set())
