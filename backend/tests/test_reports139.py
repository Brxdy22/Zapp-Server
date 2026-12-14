"""dev139 Report a problem (reports.py): merge window, rate limit, kid / device rules, admin only queue, apply PATCH
bodies (fake Dispatcharr), undo + changed guard + force, number / Teamarr guards, busy codes never dead, prune,
/api/sync rep for admins only, migration v11. No network."""
import asyncio
import copy
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import db, kids, live, main, reports
from zapp.kids import Kids

ADMIN_SID, USER_SID = 7, 8


class Resp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._d = data
        self.content = json.dumps(data).encode()
        self.headers = {"content-length": str(len(self.content))}

    def json(self):
        return copy.deepcopy(self._d)


class FakeDc:
    """Dispatcharr stand-in: channels by id, streams, logos; records every write."""

    def __init__(self):
        self.ch = {
            10: {"id": 10, "name": "News One", "channel_number": 12.0, "tvg_id": None, "logo_id": 5, "epg_data_id": 100,
                 "streams": [201, 202, 203], "auto_created": False, "override": None},
            11: {"id": 11, "name": "Game", "channel_number": 5024.0, "tvg_id": None, "logo_id": 6, "epg_data_id": None,
                 "streams": [301], "auto_created": False, "override": None},
            12: {"id": 12, "name": "Event", "channel_number": 40.0, "tvg_id": "teamarr-event-123", "logo_id": None,
                 "epg_data_id": 101, "streams": [], "auto_created": False, "override": None},
            13: {"id": 13, "name": "Auto", "channel_number": 41.0, "tvg_id": None, "logo_id": 7, "epg_data_id": None,
                 "streams": [401], "auto_created": True, "override": {"name": "Old"}},
        }
        self.streams = {201: ("Feed A", 1), 202: ("Feed B", 2), 203: ("Feed C", 1)}
        self.writes = []
        self.gets = []
        self.fail_patch = False

    async def get(self, path, params=None, timeout=None):
        self.gets.append(path)
        if path.startswith("/api/channels/channels/"):
            cid = int(path.rstrip("/").rsplit("/", 1)[1])
            return Resp(200, self.ch[cid]) if cid in self.ch else Resp(404, {})
        if path == "/api/channels/streams/":
            ids = [int(x) for x in params["ids"].split(",")]
            return Resp(200, [{"id": i, "name": self.streams[i][0], "m3u_account": self.streams[i][1],
                               "url": "http://secret/x.ts"} for i in reversed(ids) if i in self.streams])
        return Resp(404, {})

    async def get_json(self, path, params=None, timeout=None):
        self.gets.append(path)
        if path == "/api/epg/epgdata/":
            return [{"id": 100, "name": "News One", "tvg_id": "news.one", "epg_source": 1},
                    {"id": 101, "name": "Sports Two", "tvg_id": "sports.two", "epg_source": 1}]
        if path == "/api/epg/sources/":
            return [{"id": 1, "name": "Guide A", "url": "http://x", "username": "u"}]
        if path == "/api/channels/logos/":
            return {"results": [{"id": 9, "name": "News logo", "url": "http://x/9.png"}]}
        raise AssertionError(path)

    async def patch(self, path, json=None, timeout=None):
        self.writes.append(("PATCH", path, copy.deepcopy(json)))
        if self.fail_patch:
            return Resp(500, {})
        cid = int(path.rstrip("/").rsplit("/", 1)[1])
        c = self.ch[cid]
        for k, v in json.items():
            if k == "override":
                ov = dict(c.get("override") or {})
                for f, x in v.items():
                    if x is None:
                        ov.pop(f, None)
                    else:
                        ov[f] = x
                c["override"] = ov or None
            else:
                c[k] = v
        return Resp(200, {**c, "effective_name": (c.get("override") or {}).get("name") or c["name"]})

    async def post(self, path, json=None, timeout=None):
        self.writes.append(("POST", path, copy.deepcopy(json)))
        return Resp(201, {"id": 77, **json})


class FakeAuth:
    required = True

    def is_admin(self, sid):
        return sid == ADMIN_SID


def _ident(app):
    """Test middleware: headers x-sid / x-dev / x-pid set the scope state main.app's middleware would set."""
    async def mw(scope, receive, send):
        if scope["type"] == "http":
            h = {k.decode(): v.decode() for k, v in scope["headers"]}
            st = scope.setdefault("state", {})
            st["sid"] = int(h["x-sid"]) if "x-sid" in h else None
            if "x-dev" in h:
                st["device"] = int(h["x-dev"])
            st["profile"] = int(h.get("x-pid", 1))
        return await app(scope, receive, send)
    return mw


def _kids(kid_pid=None):
    k = Kids.__new__(Kids)
    k.cfg, k.allow, k.ranks = {}, {}, {}
    if kid_pid:
        k._put(kid_pid, {"groups": [1], "mcap": None, "tcap": None})
    return k


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.dc = FakeDc()
        app = Starlette(routes=[Route(p, f, methods=m) for p, f, m in reports.ROUTES]
                        + [Route("/api/sync", main.sync_status, methods=["GET", "POST"])])
        s = app.state
        s.db = self.conn
        s.dc = self.dc
        s.reports = self.rp = reports.Reports(self.conn)
        chans = [{"id": c["id"], "uuid": f"u{c['id']}", "number": c["channel_number"], "name": c["name"],
                  "logo_id": c["logo_id"], "tvg_id": c["tvg_id"], "group_id": 1} for c in self.dc.ch.values()]
        s.channels = SimpleNamespace(by_id={c["id"]: c for c in chans}, refreshed=0)

        async def ch_refresh():
            s.channels.refreshed += 1
        s.channels.refresh = ch_refresh
        s.guide = SimpleNamespace(data={"10": [{"title": "Morning News", "start": "", "end": ""}]}, refreshed=0)

        async def now_prog(cid, t):
            return {"title": "Morning News"} if cid == 10 else None

        async def g_refresh():
            s.guide.refreshed += 1
        s.guide.now_prog, s.guide.refresh = now_prog, g_refresh
        s.live = SimpleNamespace(jobs={}, fails={})
        s.srcinfo = SimpleNamespace(status=(0.0, None), streams={})
        s.auth = FakeAuth()
        s.kids = _kids(3)
        s.profiles = SimpleNamespace(rows={1: {"name": "Main"}, 3: {"name": "Kids"}})
        s.devices = SimpleNamespace(meta={5: {"name": "Den"}})
        s.sources = SimpleNamespace(accounts=self._accts)
        s.sync = SimpleNamespace(status=lambda: {"on": False})
        s.dwatch = SimpleNamespace(status=lambda: {"rev": 0}, sigs={})
        self.app = app
        self.c = TestClient(_ident(app))
        self.c.__enter__()  # one event loop for the whole test (background refresh tasks run on it)

    async def _accts(self):
        return [{"id": 1, "name": "Account 1"}, {"id": 2, "name": "Account 2"}]

    def tearDown(self):
        self.c.__exit__(None, None, None)
        self.conn.close()
        self.tmp.cleanup()

    def post(self, body, **h):
        return self.c.post("/api/reports", json=body, headers={k.replace("_", "-"): str(v) for k, v in h.items()})

    def admin_post(self, path, body=None):
        return self.c.post(path, json=body or {}, headers={"x-sid": str(ADMIN_SID)})

    def admin_get(self, path):
        return self.c.get(path, headers={"x-sid": str(ADMIN_SID)})


class Pure(unittest.TestCase):
    def test_guards(self):
        self.assertIsNone(reports.guard_of({"number": 4999, "tvg_id": "x.us"}))
        self.assertEqual(reports.guard_of({"number": 5000}), "num")
        self.assertEqual(reports.guard_of({"channel_number": 5024.0}), "num")
        self.assertEqual(reports.guard_of({"effective_channel_number": "6000.0"}), "num")
        self.assertEqual(reports.guard_of({"number": 40, "tvg_id": "teamarr-event-2610091"}), "teamarr")
        self.assertEqual(reports.guard_of({"number": 5003, "tvg_id": "teamarr-event-1-feed-2"}), "teamarr")
        self.assertEqual(reports.guard_of({"effective_tvg_id": "Teamarr-event-9"}), "teamarr")
        for ch in ({"tvg_id": None}, {"tvg_id": "news.teamarr-like"}, {}, None, {"number": None}):
            self.assertIsNone(reports.guard_of(ch), ch)

    def test_busy_codes_never_dead(self):
        for c in (429, 458, 503, 509):
            self.assertTrue(reports.is_busy(c))
            self.assertTrue(reports.fail_row({"status": c, "reason": "upstream"})["busy"])
        for c in (404, 500, 502, 0, None, True):
            self.assertFalse(reports.is_busy(c))
        self.assertFalse(reports.fail_row({"status": 404, "reason": "upstream"})["busy"])
        fails = [{"sid": 1, "busy": True}, {"sid": 1, "busy": True}, {"sid": 2, "busy": True}, {"sid": 2, "busy": False}]
        self.assertTrue(reports.busy_only(fails, 1))
        self.assertFalse(reports.busy_only(fails, 2))
        self.assertFalse(reports.busy_only(fails, 3))  # no failure known: not "busy only"

    def test_plan_bodies(self):
        ch = {"id": 1, "name": "A", "logo_id": 5, "epg_data_id": 100, "streams": [1, 2, 3], "auto_created": False}
        self.assertEqual(reports.plan(ch, "name", "B")[0], {"name": "B"})
        self.assertEqual(reports.plan(ch, "logo", {"logo_id": 9})[0], {"logo_id": 9})
        self.assertEqual(reports.plan(ch, "epg", {"epg_data_id": 101})[0], {"epg_data_id": 101})
        b, s = reports.plan(ch, "stream_bottom", {"stream_id": 1})
        self.assertEqual((b, s["before"]), ({"streams": [2, 3, 1]}, {"streams": [1, 2, 3]}))
        self.assertEqual(reports.plan(ch, "stream_remove", {"stream_id": 2})[0], {"streams": [1, 3]})
        self.assertEqual(reports.plan(ch, "stream_remove", {"stream_id": 9}), (None, None))
        auto = {**ch, "auto_created": True, "override": {"name": "Old"}}
        b, s = reports.plan(auto, "name", "New")
        self.assertEqual((b, s["before"], reports.undo_body(s)),
                         ({"override": {"name": "New"}}, {"name": "Old"}, {"override": {"name": "Old"}}))
        b, s = reports.plan(auto, "logo", {"logo_id": 3})
        self.assertEqual(reports.undo_body(s), {"override": {"logo_id": None}})  # cleared again on undo

    def test_check_value(self):
        cv = reports.check_value
        self.assertEqual(cv("name", "  X "), "X")
        for bad in ("", "  ", "x" * 201, 5, None):
            self.assertIsNone(cv("name", bad))
        self.assertEqual(cv("logo", {"url": "https://x/y.png"}), {"url": "https://x/y.png"})
        self.assertIsNone(cv("logo", {"url": "javascript:alert(1)"}))
        self.assertIsNone(cv("epg", {"epg_data_id": True}))
        self.assertIsNone(cv("stream_bottom", {"stream_id": -1}))
        self.assertIsNone(cv("nope", {}))


class Post(Base):
    def test_post_merge_window(self):
        r = self.post({"cid": 10, "kind": "dead", "note": " stops ", "eng": "native"}, x_sid=USER_SID)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual((j["ok"], j["n"], j["merged"]), (True, 1, False))
        self.assertEqual(self.rp.open, 1)
        j2 = self.post({"cid": 10, "kind": "dead"}, x_sid=ADMIN_SID).json()
        self.assertEqual((j2["id"], j2["n"], j2["merged"]), (j["id"], 2, True))
        self.assertEqual(self.rp.open, 1)
        self.assertNotEqual(self.post({"cid": 10, "kind": "name"}, x_sid=USER_SID).json()["id"], j["id"])
        self.assertEqual(self.rp.open, 2)
        # older than an hour: a new row
        self.conn.execute("UPDATE reports SET updated = updated - 3700 WHERE id = ?", (j["id"],))
        self.conn.commit()
        j3 = self.post({"cid": 10, "kind": "dead"}, x_sid=USER_SID).json()
        self.assertEqual((j3["n"], j3["merged"]), (1, False))
        self.assertNotEqual(j3["id"], j["id"])
        self.assertEqual(self.rp.open, 3)
        row = self.conn.execute("SELECT note, facts FROM reports WHERE id = ?", (j["id"],)).fetchone()
        self.assertEqual(row[0], "stops")
        f = json.loads(row[1])
        self.assertEqual((f["prog"], f["noguide"], f["eng"]), ("Morning News", False, None))

    def test_bad_kind_and_cid(self):
        self.assertEqual(self.post({"cid": 10, "kind": "ugly"}, x_sid=USER_SID).json()["code"], "kind")
        r = self.post({"cid": 999, "kind": "dead"}, x_sid=USER_SID)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "cid"))
        self.assertEqual(self.post({"cid": "10", "kind": "dead"}, x_sid=USER_SID).status_code, 404)
        r = self.c.post("/api/reports", content=b"x" * 3000, headers={"x-sid": "8"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.dc.gets, [])  # never a Dispatcharr call on the report path

    def test_rate_limit(self):
        for i in range(reports.RATE_N):
            self.assertEqual(self.post({"cid": 10, "kind": "dead"}, x_sid=USER_SID).status_code, 200)
        r = self.post({"cid": 10, "kind": "dead"}, x_sid=USER_SID)
        self.assertEqual((r.status_code, r.json()["code"]), (429, "rate"))
        self.assertEqual(self.post({"cid": 10, "kind": "dead"}, x_dev=5).status_code, 200)  # own budget
        self.assertTrue(self.rp.rate_ok(("s", USER_SID), time.time() + reports.RATE_S + 1))  # window over

    def test_kid_and_device_note_dropped(self):
        j = self.post({"cid": 10, "kind": "logo", "note": "hello"}, x_sid=USER_SID, x_pid=3).json()
        row = self.conn.execute("SELECT note, kid, by FROM reports WHERE id = ?", (j["id"],)).fetchone()
        self.assertEqual(row, (None, 1, "Kids"))
        j = self.post({"cid": 10, "kind": "name", "note": "hello"}, x_dev=5).json()
        row = self.conn.execute("SELECT note, kid, by FROM reports WHERE id = ?", (j["id"],)).fetchone()
        self.assertEqual(row, (None, 0, "TV Den"))
        # adult merging into a kid row: no longer kid-only
        self.post({"cid": 10, "kind": "logo"}, x_sid=USER_SID)
        self.assertEqual(self.conn.execute("SELECT kid, n FROM reports WHERE kind = 'logo'").fetchone(), (0, 2))

    def test_facts_from_memory(self):
        lv = live.Live.__new__(live.Live)
        lv.fails, lv.src_of = {}, (lambda u: (202, "Feed B"))
        lv.note_fail("u10", {"reason": "busy", "status": 458, "detail": "max"})
        lv.note_fail("u10", {"reason": "upstream", "status": 404, "detail": "gone"})
        self.app.state.live = SimpleNamespace(jobs={}, fails=lv.fails)
        self.app.state.srcinfo.status = (time.monotonic(), {"channels": [{"channel_id": "u10", "stream_id": "203",
                                                                          "stream_name": "Feed C"}]})
        j = self.post({"cid": 10, "kind": "timeout", "eng": "hls"}, x_sid=USER_SID).json()
        it = self.admin_get("/api/reports").json()["items"][0]
        self.assertEqual(it["id"], j["id"])
        f = it["facts"]
        self.assertEqual((f["src"], f["err"], f["busy"], f["eng"], f["prog"]), ("Feed C", "404 gone", False, "hls",
                                                                                 "Morning News"))
        self.assertEqual([(x["sid"], x["code"], x["busy"]) for x in f["fails"]], [(202, 458, True), (202, 404, False)])
        self.assertEqual(reports.src_of(self.app.state, "u10"), (203, "Feed C"))
        # no guide data for a channel: noguide
        self.post({"cid": 13, "kind": "guide"}, x_sid=USER_SID)
        it = [i for i in self.admin_get("/api/reports").json()["items"] if i["cid"] == 13][0]
        self.assertTrue(it["facts"]["noguide"])

    def test_live_fail_ring(self):
        lv = live.Live.__new__(live.Live)
        lv.fails, lv.src_of = {}, None
        for i in range(live.FAILS_KEEP + 3):
            lv.note_fail("a", {"reason": "upstream", "status": 500 + i})
        self.assertEqual(len(lv.fails["a"]), live.FAILS_KEEP)
        self.assertEqual(lv.fails["a"][-1]["status"], 500 + live.FAILS_KEEP + 2)
        for i in range(live.FAILS_CHANS + 5):
            lv.note_fail(f"c{i}", {"reason": "busy", "status": 429})
        self.assertEqual(len(lv.fails), live.FAILS_CHANS)


class Admin(Base):
    def _report(self, cid=10, kind="dead"):
        return self.post({"cid": cid, "kind": kind}, x_sid=USER_SID).json()["id"]

    def test_non_admin_denied(self):
        rid = self._report()
        for h in ({"x-sid": str(USER_SID)}, {"x-dev": "5"}, {"x-sid": str(ADMIN_SID), "x-pid": "3"}, {}):
            for m, p in (("GET", "/api/reports"), ("GET", "/api/reports/epg?q=n"), ("GET", "/api/reports/logos?q=n"),
                         ("GET", f"/api/reports/{rid}/streams"), ("POST", f"/api/reports/{rid}/apply"),
                         ("POST", f"/api/reports/{rid}/undo"), ("POST", f"/api/reports/{rid}/dismiss")):
                r = self.c.request(m, p, headers=h, json={})
                self.assertEqual((r.status_code, r.json().get("code")), (403, "admin"), (h, p))
        self.assertEqual(self.dc.gets, [])
        self.assertEqual(self.dc.writes, [])

    def test_kid_routes(self):
        k = _kids(3)
        self.assertFalse(k.refuse(3, "/api/reports", "POST"))  # kid may send a report
        for p, m in (("/api/reports", "GET"), ("/api/reports/1/apply", "POST"), ("/api/reports/1/undo", "POST"),
                     ("/api/reports/1/dismiss", "POST"), ("/api/reports/1/streams", "GET"),
                     ("/api/reports/epg", "GET"), ("/api/reports/logos", "GET")):
            self.assertTrue(k.refuse(3, p, m), p)
            self.assertFalse(k.refuse(1, p, m), p)  # normal profile: the handler decides (admin)

    def test_list_and_dismiss(self):
        rid = self._report()
        j = self.admin_get("/api/reports").json()
        self.assertEqual(j["open"], 1)
        it = j["items"][0]
        self.assertEqual((it["cid"], it["num"], it["name"], it["logo"], it["kind"], it["status"], it["guard"],
                          it["can_undo"], it["by"], it["kid"]),
                         (10, 12.0, "News One", "/api/logo/5", "dead", "open", None, False, "Main", False))
        r = self.admin_post(f"/api/reports/{rid}/dismiss")
        self.assertEqual(r.json()["item"]["status"], "dismissed")
        self.assertEqual(self.rp.open, 0)
        self.assertEqual(self.admin_get("/api/reports").json()["items"], [])
        self.assertEqual(len(self.admin_get("/api/reports?st=all").json()["items"]), 1)
        self.assertEqual(self.admin_post("/api/reports/999/dismiss").status_code, 404)

    def test_apply_bodies(self):
        cases = [(10, "name", "News 1", ("PATCH", "/api/channels/channels/10/", {"name": "News 1"})),
                 (10, "epg", {"epg_data_id": 101}, ("PATCH", "/api/channels/channels/10/", {"epg_data_id": 101})),
                 (10, "logo", {"logo_id": 9}, ("PATCH", "/api/channels/channels/10/", {"logo_id": 9})),
                 (10, "stream_bottom", {"stream_id": 201},
                  ("PATCH", "/api/channels/channels/10/", {"streams": [202, 203, 201]})),
                 (13, "name", "Auto Fixed", ("PATCH", "/api/channels/channels/13/", {"override": {"name": "Auto Fixed"}}))]
        for cid, action, value, want in cases:
            self.dc.writes.clear()
            rid = self._report(cid, "name")
            r = self.admin_post(f"/api/reports/{rid}/apply", {"action": action, "value": value})
            self.assertEqual(r.status_code, 200, (action, r.text))
            self.assertEqual(self.dc.writes, [want])
            it = r.json()["item"]
            self.assertEqual((it["status"], it["action"], it["can_undo"]), ("applied", action, True))
            self.assertEqual(self.admin_post(f"/api/reports/{rid}/undo").status_code, 200)  # back for the next case
        self.assertEqual(self.rp.open, 0)

    def test_apply_logo_url_and_bad(self):
        rid = self._report(10, "logo")
        r = self.admin_post(f"/api/reports/{rid}/apply", {"action": "logo", "value": {"url": "https://x/l.png"}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.dc.writes, [("POST", "/api/channels/logos/", {"name": "News One", "url": "https://x/l.png"}),
                                          ("PATCH", "/api/channels/channels/10/", {"logo_id": 77})])
        r = self.admin_post(f"/api/reports/{rid}/apply", {"action": "name", "value": "X"})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "bad"))  # already applied: undo first
        rid2 = self._report(10, "name")
        for body in ({"action": "name", "value": ""}, {"action": "zap", "value": 1}, {},
                     {"action": "stream_bottom", "value": {"stream_id": 999}}):
            self.assertEqual(self.admin_post(f"/api/reports/{rid2}/apply", body).json()["code"], "bad", body)
        self.dc.fail_patch = True
        r = self.admin_post(f"/api/reports/{rid2}/apply", {"action": "name", "value": "Y"})
        self.assertEqual((r.status_code, r.json()["code"]), (502, "upstream"))
        self.assertEqual(self.admin_get("/api/reports").json()["items"][0]["status"], "open")

    def test_undo_restores_and_changed(self):
        rid = self._report(10, "timeout")
        r = self.admin_post(f"/api/reports/{rid}/apply", {"action": "stream_remove", "value": {"stream_id": 202}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.dc.ch[10]["streams"], [201, 203])
        r = self.admin_post(f"/api/reports/{rid}/undo")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.dc.ch[10]["streams"], [201, 202, 203])
        it = r.json()["item"]
        self.assertEqual((it["status"], it["can_undo"]), ("undone", False))
        self.assertEqual(self.admin_post(f"/api/reports/{rid}/undo").json()["code"], "bad")  # once
        # outside change after apply: refused, then forced
        rid = self._report(10, "name")
        self.admin_post(f"/api/reports/{rid}/apply", {"action": "name", "value": "Fixed"})
        self.dc.ch[10]["name"] = "Someone Else"
        n = len(self.dc.writes)
        r = self.admin_post(f"/api/reports/{rid}/undo")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "changed"))
        self.assertEqual(len(self.dc.writes), n)  # nothing written
        r = self.admin_post(f"/api/reports/{rid}/undo", {"force": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.dc.ch[10]["name"], "News One")

    def test_undo_override_mode(self):
        rid = self._report(13, "name")
        self.admin_post(f"/api/reports/{rid}/apply", {"action": "name", "value": "New"})
        self.assertEqual(self.dc.ch[13]["override"], {"name": "New"})
        self.assertEqual(self.admin_post(f"/api/reports/{rid}/undo").status_code, 200)
        self.assertEqual(self.dc.ch[13]["override"], {"name": "Old"})

    def test_guards_refuse(self):
        for cid, code in ((11, "guard_num"), (12, "guard_teamarr")):
            rid = self._report(cid, "name")
            r = self.admin_post(f"/api/reports/{rid}/apply", {"action": "name", "value": "X"})
            self.assertEqual((r.status_code, r.json()["code"]), (409, code))
        guards = {i["cid"]: i["guard"] for i in self.admin_get("/api/reports").json()["items"]}
        self.assertEqual(guards, {11: "num", 12: "teamarr"})
        self.assertEqual([w for w in self.dc.writes], [])

    def test_busy_stream_refusal(self):
        self.app.state.live.fails = {"u10": [{"at": 1, "reason": "busy", "status": 429, "detail": "", "sid": 202,
                                              "name": "Feed B"},
                                             {"at": 2, "reason": "upstream", "status": 458, "detail": "", "sid": 202,
                                              "name": "Feed B"},
                                             {"at": 3, "reason": "upstream", "status": 404, "detail": "", "sid": 203,
                                              "name": "Feed C"}]}
        rid = self._report(10, "dead")
        r = self.admin_post(f"/api/reports/{rid}/apply", {"action": "stream_remove", "value": {"stream_id": 202}})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "busy_stream"))
        self.assertEqual(self.dc.writes, [])
        r = self.admin_post(f"/api/reports/{rid}/apply", {"action": "stream_bottom", "value": {"stream_id": 202}})
        self.assertEqual(r.status_code, 200)  # move to bottom still allowed
        s = self.admin_get(f"/api/reports/{rid}/streams").json()["streams"]
        self.assertEqual([x["id"] for x in s], [201, 203, 202])  # channel order, not the answer's
        by = {x["id"]: x for x in s}
        self.assertEqual(by[202]["fail"], {"code": 458, "busy": True, "at": 2})
        self.assertEqual(by[203]["fail"], {"code": 404, "busy": False, "at": 3})
        self.assertIsNone(by[201]["fail"])
        self.assertEqual((by[201]["m3u"], by[202]["m3u"]), ("Account 1", "Account 2"))
        self.assertNotIn("url", json.dumps(s))
        self.admin_post(f"/api/reports/{rid}/undo")
        r = self.admin_post(f"/api/reports/{rid}/apply", {"action": "stream_remove", "value": {"stream_id": 203}})
        self.assertEqual(r.status_code, 200)  # a real failure: removable

    def test_pickers(self):
        j = self.admin_get("/api/reports/epg?q=news").json()
        self.assertEqual(j["items"], [{"id": 100, "name": "News One", "tvg_id": "news.one", "src": "Guide A"}])
        self.assertEqual(self.admin_get("/api/reports/epg?q=sports.two").json()["items"][0]["id"], 101)
        n = len(self.dc.gets)
        self.admin_get("/api/reports/epg?q=one")
        self.assertEqual(len(self.dc.gets), n)  # cached
        j = self.admin_get("/api/reports/logos?q=news").json()
        self.assertEqual(j["items"], [{"id": 9, "name": "News logo", "url": "/api/logo/9"}])
        n = len(self.dc.gets)
        self.admin_get("/api/reports/logos?q=news")
        self.assertEqual(len(self.dc.gets), n)
        self.assertEqual(self.admin_get("/api/reports/epg?q=").json()["items"], [])

    def test_refresh_after_apply(self):
        rid = self._report(10, "name")
        self.admin_post(f"/api/reports/{rid}/apply", {"action": "name", "value": "Z"})
        s = self.app.state
        t0 = time.time()
        while (s.channels.refreshed, s.guide.refreshed) != (1, 1) and time.time() - t0 < 2:
            time.sleep(0.01)
        self.assertEqual((s.channels.refreshed, s.guide.refreshed), (1, 1))

    def test_sync_rep_admin_only(self):
        self._report()
        j = self.c.get("/api/sync", headers={"x-sid": str(ADMIN_SID)}).json()
        self.assertEqual(j["rep"], 1)
        for h in ({"x-sid": str(USER_SID)}, {"x-dev": "5"}, {"x-sid": str(ADMIN_SID), "x-pid": "3"}):
            self.assertNotIn("rep", self.c.get("/api/sync", headers=h).json(), h)
        self.app.state.auth = SimpleNamespace(required=False)  # login off: the browser is the admin
        self.assertEqual(self.c.get("/api/sync").json()["rep"], 1)


class Prune(unittest.TestCase):
    def test_prune_90_days_and_count(self):
        with tempfile.TemporaryDirectory() as d:
            c = db.connect(Path(d))
            now = time.time()
            for i, age in enumerate((1, 89, 91, 200)):
                c.execute("INSERT INTO reports (cid, kind, status, created, updated) VALUES (?, 'dead', 'open', ?, ?)",
                          (i, now - age * 86400, now - age * 86400))
            c.commit()
            rp = reports.Reports(c, now=now)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM reports").fetchone()[0], 2)
            self.assertEqual(rp.open, 2)
            c.close()


class Migration(unittest.TestCase):
    def test_v11_from_v10(self):
        with tempfile.TemporaryDirectory() as d:
            c = sqlite3.connect(Path(d) / "zapp.db")
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:10]), 10)
            self.assertNotIn("reports", {r[0] for r in c.execute("SELECT name FROM sqlite_master")})
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:11]), 11)
            names = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
            self.assertTrue({"reports", "reports_key", "reports_updated"} <= names)
            db._m11_reports(c)  # again: no error
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:10]), 11)  # dev138 code: left alone
            plan = " ".join(str(r) for r in c.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM reports WHERE cid = 1 AND kind = 'dead' AND status = 'open' "
                "AND updated >= 0"))
            self.assertIn("reports_key", plan)
            c.close()


if __name__ == "__main__":
    unittest.main()
