"""0.6-dev97 DVR stage S3: schedule actions + consent. POST /api/dvr/record (guard verdict first: ok creates, conflict
409 unless confirm), stop / extend / delete / kid flag (validation, 404 / 409 passthrough, kid_ok merge keeps other
keys), kids 403 on every new route, slot asks at T-90 (allow stops only that viewer's job; skip / no answer in 60 s
= start moved 60 s forward, only while scheduled; given up = zapp.skipped + status stopped), a viewer is never
stopped without allow, no Zapp viewer = defer without asking, dvrGuard off = dry run, reverse case (cold live start
refused while a recording holds the slot), guide markers header + perf. Fake Dispatcharr, fake clock, no network,
account ids only."""
import asyncio
import copy
import json
import time
import unittest
from types import SimpleNamespace

from zapp import dvr, dvrslots, main
from zapp.body import Body

import test_kids as tk
from test_dvrslots96 import FakeSettings, chan

A, B = 5, 21
T0 = int(time.time()) + 4000  # a future start (normalize() reads the real clock for missing statuses)
SECRET = "tok3n-not-for-browsers"  # test-only


def iso(t):
    return dvr.iso(t)


def resp(code, body=None):
    return SimpleNamespace(status_code=code, json=lambda: body)


class FakeD:
    """Dispatcharr: recordings CRUD + stop / extend, channel reads with streams, /proxy/ts/status."""

    def __init__(self, chans=None, status=None):
        self.recs = {}
        self.nid = 100
        self.chans = chans or {}
        self.status = status or {"channels": []}
        self.calls = []  # (method, path, json) of writes

    def add(self, ch, start, end, status=None, **cp):
        self.nid += 1
        props = {"file_path": "/data/recordings/x.mkv", **cp}
        if status:
            props["status"] = status
        self.recs[self.nid] = {"id": self.nid, "channel": ch, "start_time": iso(start), "end_time": iso(end),
                               "task_id": SECRET, "custom_properties": props}
        return self.nid

    def _id(self, path):
        return int(path[len(dvr.PATH):].split("/")[0])

    async def get_json(self, path, **kw):
        if path == dvr.PATH:
            return [copy.deepcopy(r) for r in self.recs.values()]
        if path == "/proxy/vod/stats/":
            return {"vod_connections": []}
        if path.startswith("/api/channels/channels/"):
            return self.chans[int(path.rstrip("/").rsplit("/", 1)[1])]
        raise AssertionError(path)

    async def get(self, path, **kw):
        if path == "/proxy/ts/status":
            return resp(200, self.status)
        r = self.recs.get(self._id(path))
        return resp(200, copy.deepcopy(r)) if r else resp(404, {"detail": "Not found."})

    async def post(self, path, json=None, **kw):
        self.calls.append(("POST", path, json))
        if path == dvr.PATH:
            if dvr._ts(json["end_time"]) < time.time():
                return resp(400, {"non_field_errors": ["End time must be in the future."]})
            self.nid += 1
            row = {"id": self.nid, "channel": json["channel"], "start_time": json["start_time"],
                   "end_time": json["end_time"], "task_id": SECRET, "custom_properties": json["custom_properties"]}
            self.recs[self.nid] = row
            return resp(201, copy.deepcopy(row))
        r = self.recs.get(self._id(path))
        if r is None:
            return resp(404, {"detail": "Not found."})
        cp = r["custom_properties"]
        if path.endswith("/stop/"):
            if cp.get("status") in ("completed", "stopped", "failed", "interrupted"):
                return resp(409, {"success": False, "error": f"Recording already in terminal state at {cp['file_path']}"})
            cp["status"] = "stopped"
            return resp(200, {"success": True})
        if path.endswith("/extend/"):
            r["end_time"] = iso(dvr._ts(r["end_time"]) + 60 * json["extra_minutes"])
            return resp(200, {"success": True, "extra_minutes": json["extra_minutes"]})
        raise AssertionError(path)

    async def patch(self, path, json=None, **kw):
        self.calls.append(("PATCH", path, json))
        r = self.recs.get(self._id(path))
        if r is None:
            return resp(404, {"detail": "Not found."})
        if "custom_properties" in json:  # Dispatcharr: whole dict replaced, server-owned keys kept
            keep = {k: v for k, v in r["custom_properties"].items() if k in dvr.SERVER_KEYS}
            r["custom_properties"] = {**{k: v for k, v in json["custom_properties"].items()
                                         if k not in dvr.SERVER_KEYS}, **keep}
        if "start_time" in json:
            r["start_time"] = json["start_time"]
        return resp(200, copy.deepcopy(r))

    async def delete(self, path, **kw):
        self.calls.append(("DELETE", path, None))
        return resp(204) if self.recs.pop(self._id(path), None) else resp(404, {"detail": "Not found."})


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def job(name, *viewers):
    return SimpleNamespace(alive=True, name=name, viewers={v: 0 for v in viewers})


def setup(chans=None, status=None, jobs=None, clock=None, **kw):
    dc = FakeD(chans, status)
    d = dvr.Dvr(dc, "/nonexistent", ttl=0)
    src = SimpleNamespace(p2a={51: A, 52: B}, limits={A: 0, B: 2}, limit=lambda a: None)
    dropped = []
    jobs = jobs if jobs is not None else {}

    def drop(j):
        dropped.append(j.name)
        for u, x in list(jobs.items()):
            if x is j:
                del jobs[u]

    live = SimpleNamespace(jobs=jobs, _drop=drop)
    chs = SimpleNamespace(by_id={cid: {"uuid": c["uuid"], "name": c["name"]} for cid, c in (chans or {}).items()})
    g = dvrslots.Guard(dc, d, live, src, FakeSettings(**kw), chs, clock=clock or Clock(T0))
    return g, d, dc, dropped, jobs


# account A full: two channels stream on it (u20 via a Zapp job, u30 an outside viewer)
CHANS = {10: chan("u10", "Sports One", A), 20: chan("u20", "News", A), 30: chan("u30", "Movies", A),
         40: chan("u40", "Docs", B), 50: chan("u50", "Kids", A)}
FULL = {"channels": [{"channel_id": "u20", "m3u_profile_id": 51, "channel_name": "News"},
                     {"channel_id": "u30", "m3u_profile_id": 51, "channel_name": "Movies"}]}


def run(co):
    return asyncio.run(co)


class Writes(unittest.TestCase):
    def test_create_stop_extend_delete_and_merge(self):
        g, d, dc, _, _ = setup(CHANS)
        row = run(d.create(10, T0, T0 + 1800, dvr.clean_program({"title": "Match", "description": "x" * 5000,
                                                                  "start_time": iso(T0), "bogus": 1}), False))
        self.assertEqual((row["ch"], row["status"], row["title"], row["kid_ok"]), (10, "scheduled", "Match", False))
        body = dc.calls[0][2]
        self.assertEqual(body["custom_properties"]["zapp"], {"kid_ok": False, "hand": True})  # dev105 hand flag
        self.assertEqual(len(body["custom_properties"]["program"]["description"]), 2000)
        self.assertNotIn("bogus", body["custom_properties"]["program"])
        rid = row["id"]
        dc.recs[rid]["custom_properties"]["zapp"]["pid"] = 7  # another Zapp key: kept by the kid flag
        dc.recs[rid]["custom_properties"]["comskip"] = {"status": "done"}
        dc.recs[rid]["custom_properties"]["file_path"] = "/data/recordings/x.mkv"  # server-owned (pipeline wrote it)
        row = run(d.tag(rid, kid_ok=True))
        cp = dc.recs[rid]["custom_properties"]
        self.assertEqual(cp["zapp"], {"kid_ok": True, "hand": True, "pid": 7})
        self.assertEqual((cp["comskip"], cp["file_path"], cp["program"]["title"]), ({"status": "done"}, "/data/recordings/x.mkv", "Match"))
        self.assertNotIn("file_path", dc.calls[-1][2]["custom_properties"])  # server-owned keys never sent back
        self.assertTrue(row["kid_ok"])
        dc.recs[rid]["custom_properties"]["status"] = "recording"
        run(d.extend(rid, 30))
        self.assertEqual(dvr._ts(dc.recs[rid]["end_time"]), T0 + 1800 + 1800)
        run(d.stop(rid))
        with self.assertRaises(dvr.DvrError) as e:
            run(d.stop(rid))
        self.assertEqual((e.exception.status, e.exception.msg), (409, "recording already finished"))
        self.assertNotIn("/data", e.exception.msg)
        run(d.delete(rid))
        with self.assertRaises(dvr.DvrError) as e:
            run(d.delete(rid))
        self.assertEqual(e.exception.status, 404)

    def test_move_start_only_while_scheduled(self):
        g, d, dc, _, _ = setup(CHANS)
        rid = dc.add(10, T0, T0 + 1800, "scheduled")
        self.assertTrue(run(d.move_start(rid, T0 + 60)))
        self.assertEqual(dc.recs[rid]["start_time"], iso(T0 + 60))
        dc.recs[rid]["custom_properties"]["status"] = "recording"
        n = len(dc.calls)
        self.assertFalse(run(d.move_start(rid, T0 + 120)))
        self.assertEqual(len(dc.calls), n)  # no PATCH once recording

    def test_marks_memo_and_perf(self):
        g, d, dc, _, _ = setup(CHANS)
        self.assertIsNone(d.marks())  # no list yet = DVR unknown
        for i in range(200):
            dc.add(10 + i % 4, T0 + i * 60, T0 + i * 60 + 1800, "scheduled" if i % 3 else "completed")
        dc.add(20, T0 - 600, T0 + 600, "recording")
        run(d.list())
        t = time.perf_counter()
        j, tag = d.marks()
        ms = (time.perf_counter() - t) * 1000
        m = json.loads(j)
        self.assertTrue(all(len(x) == 5 for x in m) and tag)
        self.assertIn([20, T0 - 600, T0 + 600, dc.nid, 1], m)
        self.assertLessEqual(len(m), 200)
        self.assertLess(ms, 20, ms)
        t = time.perf_counter()
        for _ in range(1000):
            self.assertIs(d.marks()[0], j)  # memo: same list object, no work
        self.assertLess((time.perf_counter() - t) * 1000, 20)
        g2, d2, dc2, _, _ = setup()
        run(d2.list())
        self.assertEqual(d2.marks(), ("[]", ""))

    def test_markers_over_200_keep_nearest_and_cap_bytes(self):
        """dev105: >200 rows (list newest first) keep the NEAREST starts, inside the guide window, under MARK_BYTES."""
        g, d, dc, _, _ = setup(CHANS)
        for i in range(400):
            dc.add(10 + i % 4, T0 + i * 600, T0 + i * 600 + 1800, "scheduled")
        run(d.list())
        j, tag = d.marks()
        m = json.loads(j)
        self.assertLessEqual(len(j), dvr.MARK_BYTES)
        self.assertEqual(m[0][1], T0)  # the soonest kept
        self.assertEqual([x[1] for x in m], sorted(x[1] for x in m))
        self.assertGreater(len(m), 40)
        j2, _ = d.marks(T0 + 86400, T0 + 2 * 86400)  # a later day: its own rows only
        m2 = json.loads(j2)
        self.assertTrue(m2 and all(x[2] > T0 + 86400 and x[1] < T0 + 2 * 86400 for x in m2))
        self.assertIs(d.marks(T0 + 86400, T0 + 2 * 86400)[0], j2)  # memo per window


class Asks(unittest.TestCase):
    def mk(self, zapp_jobs=True, **kw):
        jobs = {"u20": job("News", "v1")} if zapp_jobs else {}
        self.clock = Clock(T0 - 300)
        g, d, dc, dropped, jobs = setup(CHANS, FULL, jobs, self.clock, **kw)
        self.rid = dc.add(10, T0, T0 + 1800, "scheduled", program={"title": "Match"})
        return g, d, dc, dropped, jobs

    def tick(self, g, t):
        self.clock.t = t
        return run(g.tick(t))

    def test_ask_allow_stops_only_that_viewer(self):
        g, d, dc, dropped, jobs = self.mk()
        self.tick(g, T0 - 300)
        self.assertEqual(g.asks_list(), [])
        self.tick(g, T0 - 90)
        a = g.asks_list()
        self.assertEqual(len(a), 1)
        a = a[0]
        self.assertEqual((a["rec"], a["title"], a["channel"], a["account"], a["victim_channel"], a["victims"], a["left"]),
                         (self.rid, "Match", "Sports One", A, "News", [20], 60))
        self.assertFalse(any(k.startswith("_") for k in a))
        self.assertEqual(dropped, [])  # asking stops nobody
        self.tick(g, T0 - 60)
        self.assertEqual(dropped, [])
        self.assertEqual([c for c in dc.calls if c[0] == "PATCH"], [])
        r = run(g.answer(self.rid, "allow", 20))
        self.assertEqual((r["answer"], r["stopped"], dropped), ("allow", "News", ["News"]))
        self.assertIsNone(run(g.answer(self.rid, "allow")))  # answered: gone
        self.assertEqual([c for c in dc.calls if c[0] == "PATCH"], [])  # recording keeps its start
        # the slot freed for the recording stays held: a new cold start on that account is refused
        rb = run(g.blocker(50, "v9", T0 - 30))
        self.assertEqual(rb, {"rec": self.rid, "title": "Match"})
        self.assertIsNone(run(g.blocker(40, "v9", T0 - 30)))  # another account: free

    def test_skip_defers_and_rechecks_each_minute(self):
        g, d, dc, dropped, jobs = self.mk()
        self.tick(g, T0 - 90)
        r = run(g.answer(self.rid, "skip"))
        self.assertEqual(r, {"answer": "skip", "defer": "moved"})
        self.assertEqual(dropped, [])
        self.assertEqual(dc.recs[self.rid]["start_time"], iso(T0 + 60))
        # deferred: checked again 15 s before the new start, no new ask, moved again while still full
        w = self.tick(g, T0 - 80)
        self.assertEqual(g.asks_list(), [])
        self.tick(g, T0 + 45)
        self.assertEqual(dc.recs[self.rid]["start_time"], iso(T0 + 120))
        self.assertEqual(g.asks_list(), [])
        self.assertEqual(dropped, [])
        # the viewer leaves: next check allows, start stays
        del jobs["u20"]
        dc.status = {"channels": [FULL["channels"][1]]}
        g.srcinfo = None
        n = len(dc.calls)
        self.tick(g, T0 + 105)
        self.assertEqual(g.decisions[-1]["decision"], "allow")
        self.assertEqual(len(dc.calls), n)
        self.assertGreater(w, 0)

    def test_no_answer_in_60s_is_skip_never_allow(self):
        g, d, dc, dropped, jobs = self.mk()
        self.tick(g, T0 - 90)
        self.assertEqual(self.tick(g, T0 - 60), 30)  # wakes when the ask runs out
        self.tick(g, T0 - 30)
        self.assertEqual((g.asks_list(), dropped), ([], []))
        self.assertEqual(dc.recs[self.rid]["start_time"], iso(T0 + 60))
        self.assertIn("no answer", " ".join(x["text"] for x in g.decisions))
        self.assertIsNone(run(g.answer(self.rid, "allow")))  # too late: never stops the viewer
        self.assertEqual(dropped, [])
        self.assertIn("u20", jobs)

    def test_given_up_at_end_tags_skipped(self):
        g, d, dc, dropped, jobs = self.mk()
        r = dc.recs[self.rid]
        r["end_time"] = iso(T0 + 100)
        run(d.list())
        self.tick(g, T0 - 90)
        run(g.answer(self.rid, "skip"))
        cp = dc.recs[self.rid]["custom_properties"]
        self.assertEqual((cp["status"], cp["zapp"]["skipped"], cp["file_path"]), ("stopped", True, "/data/recordings/x.mkv"))
        self.assertEqual(dc.recs[self.rid]["start_time"], iso(T0))

    def test_no_zapp_viewer_defers_without_asking(self):
        g, d, dc, dropped, jobs = self.mk(zapp_jobs=False)  # account full by outside viewers only
        self.tick(g, T0 - 90)
        self.assertEqual(g.asks_list(), [])
        self.assertEqual(g.decisions[-1]["decision"], "defer")
        self.assertEqual(dc.recs[self.rid]["start_time"], iso(T0 + 60))
        # full by other recordings only (nobody watching): defer too
        g, d, dc, dropped, jobs = setup(CHANS, {"channels": []}, {}, Clock(T0 - 90))
        rid = dc.add(10, T0, T0 + 1800, "scheduled")
        dc.add(20, T0 - 60, T0 + 900, "scheduled")
        dc.add(30, T0 - 60, T0 + 900, "scheduled")
        run(g.tick(T0 - 90))
        self.assertEqual((g.asks_list(), dc.recs[rid]["start_time"]), ([], iso(T0 + 60)))

    def test_defer_only_before_recording(self):
        g, d, dc, dropped, jobs = self.mk()
        self.tick(g, T0 - 90)
        dc.recs[self.rid]["custom_properties"]["status"] = "recording"  # started meanwhile
        run(d.list())
        r = run(g.answer(self.rid, "skip"))
        self.assertEqual(r["defer"], "gone")
        self.assertEqual([c for c in dc.calls if c[0] == "PATCH"], [])
        rid2 = dc.add(30, T0, T0 + 600, "scheduled")
        run(d.list())
        dc.recs[rid2]["custom_properties"]["status"] = "recording"  # list says scheduled, Dispatcharr already started
        self.assertEqual(run(g._defer(d.rows and [x for x in d.rows if x["id"] == rid2][0], T0)), "recording")
        self.assertEqual([c for c in dc.calls if c[0] == "PATCH"], [])

    def test_guard_off_dry_run(self):
        g, d, dc, dropped, jobs = self.mk(dvrGuard=False)
        self.tick(g, T0 - 90)
        self.tick(g, T0 - 20)
        self.assertEqual((g.asks_list(), dropped, [c for c in dc.calls if c[0] != "GET"]), ([], [], []))
        self.assertIn("would ask", g.decisions[-1]["text"])
        self.assertIsNone(run(g.blocker(30, "v9", T0)))

    def test_blocker_reverse_case(self):
        # recording on channel 10 holds account A with one more viewer: a cold start of channel 30 is refused
        st = {"channels": [{"channel_id": "u10", "m3u_profile_id": 51}, {"channel_id": "u20", "m3u_profile_id": 51}]}
        g, d, dc, dropped, jobs = setup(CHANS, st, {"u20": job("News", "v1")}, Clock(T0))
        dc.add(10, T0 - 600, T0 + 600, "recording", program={"title": "Match"})
        run(d.list())
        self.assertEqual(run(g.blocker(30, "v9")), {"rec": dc.nid, "title": "Match"})
        # the same tile zapping away from its own job: that slot frees, no refusal
        self.assertIsNone(run(g.blocker(30, "v1")))
        # channel already streaming (the recorded one): shared, never refused
        self.assertIsNone(run(g.blocker(10, "v9")))
        # no recording holds the slot: unchanged behaviour (no refusal, no calls)
        g, d, dc, _, _ = setup(CHANS, FULL, {}, Clock(T0))
        dc.add(10, T0 + 600, T0 + 1200, "scheduled")
        run(d.list())
        self.assertIsNone(run(g.blocker(40, "v9")))


class Routes(unittest.TestCase):
    KEYS = tk.Routes.KEYS
    add = tk.Routes.add
    setup_kid = tk.Routes.setup_kid

    def setUp(self):
        tk.Routes.setUp(self)
        st = main._inner.state
        data = {"channels": [{"id": 1, "group_id": 10, "name": "News 1", "uuid": "u1", "tvg_id": "news.1"},
                             {"id": 3, "group_id": 20, "name": "Toons", "uuid": "u3"}], "groups": tk.DATA["groups"]}
        by_id = {c["id"]: c for c in data["channels"]}

        async def get():
            return data

        async def find(cid):
            return by_id.get(cid)

        st.channels = SimpleNamespace(get=get, find=find, data=data, by_id=by_id)
        chans = {1: chan("u1", "News 1", A), 3: chan("u3", "Toons", A), 20: chan("u20", "X", A), 30: chan("u30", "Y", A)}
        self.g, self.d, self.dc, self.dropped, self.jobs = setup(chans, {"channels": []}, {}, time.time)
        st.dvr, st.dvrguard = self.d, self.g

    def tearDown(self):
        for x in ("dvr", "dvrguard", "guide", "live"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tk.Routes.tearDown(self)

    def test_record_ok_conflict_confirm(self):
        now = int(time.time())
        r = self.c.post("/api/dvr/record", json={"ch": 1, "start": now - 300, "end": now + 1800,
                                                 "program": {"title": "Late news"}, "kid_ok": True})
        self.assertEqual(r.status_code, 200, r.text)
        it = r.json()["item"]
        self.assertEqual((it["ch"], it["title"], it["kid_ok"]), (1, "Late news", True))
        body = self.dc.calls[-1][2]
        self.assertAlmostEqual(dvr._ts(body["start_time"]), now, delta=2)  # past start clamped to now
        self.assertEqual(body["custom_properties"]["program"]["tvg_id"], "news.1")
        self.assertNotIn(SECRET, r.text)
        self.assertNotIn("/data/", r.text)
        # account A full by two other recordings at that time: 409, nothing created
        self.dc.add(20, now + 3600, now + 7200, "scheduled")
        self.dc.add(30, now + 3600, now + 7200, "scheduled")
        self.d.invalidate()
        n = len(self.dc.recs)
        r = self.c.post("/api/dvr/record", json={"ch": 3, "start": now + 3600, "end": now + 5400})
        self.assertEqual(r.status_code, 409, r.text)
        cf = r.json()["conflict"]
        self.assertEqual((cf["account"], cf["used"], cf["limit"], len(cf["overlaps"]), cf["reason"]), (A, 2, 2, 2, "account full"))
        self.assertEqual(len(self.dc.recs), n)
        self.assertNotIn("u20", r.text)  # no channel uuids
        r = self.c.post("/api/dvr/record", json={"ch": 3, "start": now + 3600, "end": now + 5400, "confirm": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["conflict"])
        self.assertEqual(len(self.dc.recs), n + 1)
        # guide markers now hold it (fresh list after the write)
        self.assertIn(r.json()["item"]["id"], [m[3] for m in json.loads(self.d.marks()[0])])

    def test_record_validation(self):
        now = int(time.time())
        for bad in ({}, {"ch": "1", "end": now + 60}, {"ch": 1, "end": now + 60, "kid_ok": "yes"},
                    {"ch": 1, "end": now + 60, "program": "x"}, {"ch": 1, "end": now + 60, "confirm": 1},
                    {"ch": 1, "start": now, "end": now + 90000}, {"ch": 1, "end": True}):
            self.assertEqual(self.c.post("/api/dvr/record", json=bad).status_code, 400, bad)
        self.assertEqual(self.c.post("/api/dvr/record", json={"ch": 1, "end": now - 10}).json()["error"],
                         "programme already ended")
        self.assertEqual(self.c.post("/api/dvr/record", json={"ch": 99, "end": now + 60}).status_code, 404)
        self.assertEqual(self.c.post("/api/dvr/record", content=b"x" * 9000).status_code, 400)

    def test_record_live_to_programme_end(self):
        now = int(time.time())

        class G:
            async def now_prog(self, cid, t):
                return {"title": "On now", "description": "d", "start": iso(now - 600), "end": iso(now + 1200)}

        main._inner.state.guide = G()
        r = self.c.post("/api/dvr/record", json={"ch": 1})
        self.assertEqual(r.status_code, 200, r.text)
        it = r.json()["item"]
        self.assertEqual((it["title"], it["end"]), ("On now", now + 1200))
        main._inner.state.guide = SimpleNamespace(now_prog=lambda c, t: asyncio.sleep(0))  # no EPG: one hour
        it = self.c.post("/api/dvr/record", json={"ch": 3}).json()["item"]
        self.assertAlmostEqual(it["end"] - it["start"], 3600, delta=2)

    def test_stop_extend_delete_kid_routes(self):
        now = int(time.time())
        rid = self.dc.add(1, now - 60, now + 600, "recording", zapp={"pid": 4})
        for bad in ({}, {"extra_minutes": "30"}, {"extra_minutes": True}, {"extra_minutes": 1.5}):
            self.assertEqual(self.c.post(f"/api/dvr/{rid}/extend", json=bad).status_code, 400, bad)
        self.assertEqual(self.c.post(f"/api/dvr/{rid}/extend", json={"extra_minutes": 9999}).status_code, 200)
        self.assertEqual(self.dc.calls[-1][2], {"extra_minutes": 240})  # clamped
        self.c.post(f"/api/dvr/{rid}/extend", json={"extra_minutes": -5})
        self.assertEqual(self.dc.calls[-1][2], {"extra_minutes": 1})
        for bad in ({}, {"kid_ok": 1}, {"kid_ok": "true"}):
            self.assertEqual(self.c.patch(f"/api/dvr/{rid}/kid", json=bad).status_code, 400, bad)
        n = len([c for c in self.dc.calls if c[0] == "PATCH"])
        r = self.c.patch(f"/api/dvr/{rid}/kid", json={"kid_ok": True})  # dev106: recording = refused, no write
        self.assertEqual((r.status_code, r.json()["reason"]), (409, "recording"), r.text)
        self.assertEqual(len([c for c in self.dc.calls if c[0] == "PATCH"]), n)
        sid = self.dc.add(1, now + 600, now + 1200, "scheduled", zapp={"pid": 4})
        r = self.c.patch(f"/api/dvr/{sid}/kid", json={"kid_ok": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.dc.recs[sid]["custom_properties"]["zapp"], {"pid": 4, "kid_ok": True})
        self.assertNotIn("/data/", r.text)
        self.assertEqual(self.c.post(f"/api/dvr/{rid}/stop").status_code, 200)
        r = self.c.post(f"/api/dvr/{rid}/stop")
        self.assertEqual((r.status_code, r.json()["error"]), (409, "recording already finished"))
        self.assertNotIn("/data/", r.text)
        self.assertEqual(self.c.delete(f"/api/dvr/{rid}").status_code, 200)
        self.assertEqual(self.c.delete(f"/api/dvr/{rid}").status_code, 404)
        self.assertEqual(self.c.post("/api/dvr/777/stop").json()["error"], "recording not found")
        self.assertEqual(self.c.post("/api/dvr/0/stop").status_code, 400)

    def test_asks_routes(self):
        self.assertEqual(self.c.get("/api/dvr/asks").json(), {"asks": []})
        self.g.asks[5] = {"rec": 5, "title": "M", "channel": "C", "ch": 1, "start": 1, "end": 2, "account": A,
                          "victim_channel": "News", "victims": [3], "_uuids": ["u3"], "expires": time.time() + 60}
        a = self.c.get("/api/dvr/asks").json()["asks"]
        self.assertEqual([x["rec"] for x in a], [5])
        self.assertNotIn("u3", json.dumps(a))
        for bad in ({}, {"answer": "yes"}, {"answer": "allow", "ch": "3"}):
            self.assertEqual(self.c.post("/api/dvr/asks/5", json=bad).status_code, 400, bad)
        self.assertEqual(self.c.post("/api/dvr/asks/6", json={"answer": "skip"}).status_code, 404)
        self.jobs["u3"] = job("Toons", "v1")
        r = self.c.post("/api/dvr/asks/5", json={"answer": "allow", "ch": 3})
        self.assertEqual((r.status_code, r.json()["stopped"], self.dropped), (200, "Toons", ["Toons"]))

    def test_kids_403_on_every_new_route(self):
        self.setup_kid()
        h = {"X-Zapp-Profile": str(self.kid)}
        now = int(time.time())
        rid = self.dc.add(3, now - 60, now + 600, "recording", zapp={"kid_ok": True})
        for m, p, b in (("POST", "/api/dvr/record", {"ch": 3, "end": now + 600}), ("POST", f"/api/dvr/{rid}/stop", None),
                        ("POST", f"/api/dvr/{rid}/extend", {"extra_minutes": 30}), ("DELETE", f"/api/dvr/{rid}", None),
                        ("PATCH", f"/api/dvr/{rid}/kid", {"kid_ok": False}), ("GET", "/api/dvr/asks", None),
                        ("POST", f"/api/dvr/asks/{rid}", {"answer": "allow"}), ("GET", "/api/dvr/status", None),
                        ("GET", "/api/dvr/guard", None)):
            self.assertEqual(self.c.request(m, p, headers=h, json=b).status_code, 403, (m, p))
        self.assertEqual([c for c in self.dc.calls if c[0] != "GET"], [])
        r = self.c.get("/api/dvr/recordings", headers=h)  # the kid list stays (kid OK rows only)
        self.assertEqual((r.status_code, [x["id"] for x in r.json()["items"]]), (200, [rid]))

    def test_guide_markers_header(self):
        class G:
            def __init__(self):
                self.b = Body({"start": "a", "end": "b", "channels": {"1": [{"title": "x" * 50}] * 400}})

            async def body(self, hours, only=None):
                return self.b

        main._inner.state.guide = gd = G()
        r = self.c.get("/api/guide?hours=12")
        self.assertNotIn("x-zapp-dvr", r.headers)  # no list read yet: DVR unknown, nothing added
        self.assertEqual(r.headers["etag"], gd.b.etag)
        run(self.d.list())
        r = self.c.get("/api/guide?hours=12")
        self.assertEqual((r.headers["x-zapp-dvr"], r.headers["etag"]), ("[]", gd.b.etag))
        now = int(time.time())
        rid = self.dc.add(1, now + 60, now + 600, "scheduled")
        self.d.invalidate()
        run(self.d.list())
        r = self.c.get("/api/guide?hours=12")
        self.assertEqual(json.loads(r.headers["x-zapp-dvr"]), [[1, now + 60, now + 600, rid, 0]])
        self.assertNotEqual(r.headers["etag"], gd.b.etag)
        self.assertEqual(r.content, gd.b.raw)  # body untouched
        r2 = self.c.get("/api/guide?hours=12", headers={"If-None-Match": r.headers["etag"]})
        self.assertEqual((r2.status_code, r2.headers["x-zapp-dvr"]), (304, r.headers["x-zapp-dvr"]))
        # perf: the guide answer with markers costs no more than without (memo; no body work)
        n = 200
        t = time.perf_counter()
        for _ in range(n):
            self.c.get("/api/guide?hours=12")
        with_m = time.perf_counter() - t
        self.d.ok = False
        t = time.perf_counter()
        for _ in range(n):
            self.c.get("/api/guide?hours=12")
        without = time.perf_counter() - t
        self.assertLess(with_m, without * 1.5 + 0.05, (with_m, without))
        self.d.ok = True
        self.setup_kid()
        r = self.c.get("/api/guide?hours=12", headers={"X-Zapp-Profile": str(self.kid)})
        self.assertNotIn("x-zapp-dvr", r.headers)  # kids: no DVR at all

    def test_record_start_bounds(self):
        """dev105: a far past / far future / huge start is a 400 (never a Dispatcharr 502), nothing sent."""
        now = int(time.time())
        for st_ in (now - 3600, now + 400 * 86400, 2 ** 52):
            r = self.c.post("/api/dvr/record", json={"ch": 1, "start": st_, "end": st_ + 600})
            self.assertEqual(r.status_code, 400, (st_, r.text))
        r = self.c.post("/api/dvr/record", json={"ch": 1, "start": now + 60, "end": 2 ** 52})
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/api/dvr/record", content=('{"ch": 1, "start": %d, "end": Infinity}' % (now + 60)).encode(),
                        headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual([c for c in self.dc.calls if c[0] == "POST"], [])
        r = self.c.post("/api/dvr/record", json={"ch": 1, "start": now - 60, "end": now + 600})  # small grace
        self.assertEqual(r.status_code, 200, r.text)
        with self.assertRaises(dvr.DvrError) as e:
            dvr.iso(10 ** 15)
        self.assertEqual(e.exception.status, 400)

    def test_kid_flag_change_drops_cached_mark(self):
        """dev105: a kid mark taken away holds at once (cached row updated, a list read across the write is not
        kept as fresh), so the recording is no longer playable for kids."""
        now = int(time.time())
        rid = self.dc.add(1, now + 600, now + 1200, "scheduled", zapp={"kid_ok": True})  # dev106: finished = 409
        run(self.d.list())
        self.assertTrue(run(self.d.get(rid))["kid_ok"])
        g = self.d.gen
        r = self.c.patch(f"/api/dvr/{rid}/kid", json={"kid_ok": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreater(self.d.gen, g)
        self.assertFalse(run(self.d.get(rid))["kid_ok"])
        self.d._put_row(rid, None, unkid=True)  # an answer without a row: the cached mark still goes
        self.assertFalse(run(self.d.get(rid))["kid_ok"])

    def test_guide_header_size_cap_and_more(self):
        """dev105: 300 markers + 80 rules: DVR headers stay under ~4 KB, nearest markers kept, rules-more tag set,
        ETag/304 kept."""
        class G:
            def __init__(self):
                self.b = Body({"start": "a", "end": "b", "channels": {}})

            async def body(self, hours, only=None):
                return self.b

        main._inner.state.guide = G()
        now = int(time.time())
        for i in range(300):
            self.dc.add(1, now + 60 + i * 120, now + 600 + i * 120, "scheduled")
        self.d.rraw = [{"tvg_id": "", "title": f"A long series rule title {i}", "mode": "all", "title_mode": "exact"}
                       for i in range(80)]
        self.d.rfetched = float("inf")
        run(self.d.list())
        r = self.c.get("/api/guide?hours=12")
        size = sum(len(r.headers.get(k, "")) for k in ("x-zapp-dvr", "x-zapp-dvr-rules", "x-zapp-dvr-rules-more"))
        self.assertLessEqual(size, 4200)
        m = json.loads(r.headers["x-zapp-dvr"])
        self.assertEqual(m[0][1], now + 60)  # nearest kept
        self.assertTrue(all(x[1] < now + 12 * 3600 + 120 for x in m))  # guide window only
        self.assertTrue(r.headers["x-zapp-dvr-rules-more"])
        r2 = self.c.get("/api/guide?hours=12", headers={"If-None-Match": r.headers["etag"]})
        self.assertEqual(r2.status_code, 304)

    def test_live_refused_while_recording_holds_slot(self):
        now = int(time.time())
        self.dc.status = {"channels": [{"channel_id": "u20", "m3u_profile_id": 51},
                                       {"channel_id": "u30", "m3u_profile_id": 51}]}
        self.dc.add(20, now - 60, now + 600, "recording", program={"title": "Match"})
        run(self.d.list())
        asked = []

        async def playlist(*a, **kw):
            asked.append(a)
            return b"#EXTM3U\n", None

        st = main._inner.state
        st.live = SimpleNamespace(jobs=self.jobs, playlist=playlist)
        st.stats = SimpleNamespace(note=lambda *a: None, conn=self.st.conn)
        r = self.c.get("/api/live/1/index.m3u8?v=abc")
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual((r.json()["reason"], r.json()["title"], r.json()["error"]),
                         ("recording", "Match", "Slot used by recording Match"))
        self.assertEqual(asked, [])
        self.jobs["u1"] = job("News 1", "x")  # already running: joins, never refused
        self.assertEqual(self.c.get("/api/live/1/index.m3u8?v=abc").status_code, 200)
        del self.jobs["u1"]
        self.dc.recs.clear()  # no recording: unchanged behaviour
        self.d.invalidate()
        run(self.d.list())
        self.assertEqual(self.c.get("/api/live/1/index.m3u8?v=abc").status_code, 200)


if __name__ == "__main__":
    unittest.main()
