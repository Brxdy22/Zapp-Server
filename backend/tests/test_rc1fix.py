"""1.0-rc1 audit fixes: body caps before buffering, linear subtitle cleaning, device token out of the access log,
kid-safe slot-busy titles, slot ask signal on the status poll + who may answer, signed link query decoding, kid
check on recording release, "contains" rule minimum, extreme ISO dates, import profile mapping, report apply lock +
kid group check, unlink during a token refresh, rule delete (skipped rows, timeout), image licence files."""
import asyncio
import json
import logging
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import dvr, dvrslots, main, osubs, reqbody, state, tvrows

import test_dvr103 as t103
import test_reports139 as t139
import test_trakt116 as t116

ROOT = Path(__file__).resolve().parents[2]


def run(co):
    return asyncio.run(co)


class StreamReq:
    """A request whose stream counts what was read (a capped read never pulls the whole body)."""

    def __init__(self, body: bytes, cl=None, chunk=1024):
        self.headers = {} if cl is None else {"content-length": str(cl)}
        self.body_bytes, self.chunk, self.read = body, chunk, 0

    async def stream(self):
        for i in range(0, len(self.body_bytes), self.chunk):
            self.read += self.chunk
            yield self.body_bytes[i:i + self.chunk]


class BodyCap(unittest.TestCase):
    def test_capped_reads(self):
        r = StreamReq(b"x" * 100, cl=100)
        self.assertEqual(run(reqbody.capped(r, 100)), b"x" * 100)
        r = StreamReq(b"x" * 10_000_000, cl=10_000_000)
        self.assertIsNone(run(reqbody.capped(r, 512)))
        self.assertEqual(r.read, 0)  # Content-Length said too big: nothing read
        r = StreamReq(b"x" * 10_000_000)  # no Content-Length (chunked): cut right after the limit
        self.assertIsNone(run(reqbody.capped(r, 2048)))
        self.assertLessEqual(r.read, 4096)
        self.assertIsNone(run(reqbody.capped(StreamReq(b"", cl="junk"), 10)))
        self.assertIs(main._capped_body, reqbody.capped)

    def test_no_uncapped_body_reads_left(self):
        for f in sorted((ROOT / "backend" / "zapp").glob("*.py")):
            if f.name == "reqbody.py":
                continue
            s = f.read_text()
            self.assertNotIn("await request.body()", s, f.name)
            self.assertNotIn("await request.json()", s, f.name)

    def test_routes_refuse_big_bodies_before_reading(self):
        from zapp import auth, chancolls, profiles, sources
        big = StreamReq(b"{}" * 5_000_000, cl=10_000_000)
        self.assertIsNone(run(auth._json(big)))
        self.assertIsNone(run(profiles._body(big)))
        self.assertEqual(big.read, 0)
        with self.assertRaises(chancolls.Refused):
            run(chancolls._json(StreamReq(b"x" * 200_000)))
        self.assertTrue(hasattr(sources, "capped") and hasattr(state, "capped") and hasattr(tvrows, "capped"))


class Subs(unittest.TestCase):
    def test_hostile_text_is_linear(self):
        for bad in ("<" * 300_000, "{\\" * 200_000, "<script" * 60_000, "<style>" + "<style" * 50_000):
            t = time.perf_counter()
            osubs._clean_text(bad)
            osubs.to_vtt("1\n00:00:01,000 --> 00:00:02,000\n" + bad + "\n")
            self.assertLess(time.perf_counter() - t, 1.0, bad[:10])

    def test_cleaning_kept(self):
        c = osubs._clean_text
        self.assertEqual(c("<i>Hi</i> <font color=red>there</font>"), "<i>Hi</i> there")
        self.assertEqual(c("a<script>x</script>b<STYLE>y</style >c"), "abc")
        self.assertEqual(c("{\\an8}Top"), "Top")
        self.assertEqual(c("1 < 2 > 0"), "1  0")  # a "< ... >" run is a tag, as before
        self.assertEqual(c("x <a<u>"), "x &lt;a<u>")  # the run stops at the next "<"
        self.assertLessEqual(len(c("y" * 100_000)), 300)


class DtLog(unittest.TestCase):
    def rec(self, path):
        return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                 ("1.2.3.4", "GET", path, "1.1", 200), None)

    def test_device_token_blanked(self):
        f = main._NoLiveAccess()
        for p in ("/api/dvr/5/play?dt=SECRETTOKEN", "/api/vod/movies/3/play?v=a1&dt=SECRETTOKEN&x=1",
                  "/api/logo/9?dt=SECRETTOKEN"):
            r = self.rec(p)
            self.assertTrue(f.filter(r))
            self.assertNotIn("SECRETTOKEN", r.getMessage())
            self.assertIn("dt=-", r.getMessage())
        r = self.rec("/api/channels?x=1")
        self.assertTrue(f.filter(r))
        self.assertIn("/api/channels?x=1", r.getMessage())
        self.assertFalse(f.filter(self.rec("/api/live/1/index.m3u8?dt=SECRETTOKEN")))  # polling: dropped as before


def _req(pid=1, kids=None, rows=None):
    st = SimpleNamespace(kids=kids, dvr=SimpleNamespace(rows=rows or []))
    return SimpleNamespace(app=SimpleNamespace(state=st), scope={"state": {"profile": pid}})


class KidTitle(unittest.TestCase):
    def test_busy_title_blank_for_kid(self):
        k = SimpleNamespace(is_kid=lambda p: p == 3)
        rows = [{"id": 7, "kid_ok": False}, {"id": 8, "kid_ok": True}]
        self.assertEqual(main._rec_title(_req(1, k, rows), {"rec": 7, "title": "Late Film"}), "Late Film")
        self.assertEqual(main._rec_title(_req(3, k, rows), {"rec": 7, "title": "Late Film"}), "")
        self.assertEqual(main._rec_title(_req(3, k, rows), {"rec": 8, "title": "Cartoon"}), "Cartoon")
        self.assertEqual(main._rec_title(_req(3, k, rows), {"rec": 99, "title": "Gone"}), "")
        b = json.loads(main._busy(2, {"rec": 7, "title": "Late Film"}, _req(3, k, rows)).body)
        self.assertEqual(b["title"], "")
        self.assertEqual(json.loads(main._busy(2, {"rec": 7, "title": "X"}).body)["title"], "")  # no request: blank

    def test_live_start_uses_kid_title(self):
        src = (ROOT / "backend" / "zapp" / "main.py").read_text()
        i = src.index("async def live_playlist")
        self.assertIn("_rec_title(request, rb)", src[i:i + 2000])


def _guard(now=1000.0):
    jobs = {"u1": SimpleNamespace(viewers={"abc1": now}), "u2": SimpleNamespace(viewers={"zz9": now})}
    g = dvrslots.Guard(None, SimpleNamespace(rows=[]), live=SimpleNamespace(jobs=jobs), clock=lambda: now)
    g.asks[5] = {"rec": 5, "title": "T", "channel": "", "ch": 1, "start": 1090, "end": 2000, "account": 2,
                 "victim_channel": "", "victims": [11], "_uuids": ["u1"], "expires": int(now) + 60}
    return g


class Asks(unittest.TestCase):
    def test_tag_and_viewer(self):
        g = _guard()
        self.assertEqual(g.ask_tag(), 1060)
        self.assertEqual(g.ask_tag(now=2000), 0)
        self.assertTrue(g.may_answer(5, "abc1"))
        self.assertFalse(g.may_answer(5, "zz9"))  # another channel's viewer
        self.assertFalse(g.may_answer(5, ""))
        self.assertTrue(g.may_answer(6, ""))  # no such ask: the answer says 404

    def _app(self, g, pid, kid=False, admin=False):
        async def mw(scope, receive, send):
            if scope["type"] == "http":
                scope.setdefault("state", {})["profile"] = pid
            return await inner(scope, receive, send)
        inner = Starlette(routes=[Route("/api/dvr/asks/{rid:int}", main.dvr_ask, methods=["POST"]),
                                  Route("/api/sync", main.sync_status, methods=["GET"])])
        s = inner.state
        s.dvrguard = g
        s.kids = SimpleNamespace(is_kid=lambda p: kid and p == pid)
        s.auth = SimpleNamespace(required=True, is_admin=lambda sid: admin)
        s.sync = SimpleNamespace(status=lambda: {"state": "ok"})
        s.dwatch = SimpleNamespace(status=lambda: {"mode": "auto"})
        return TestClient(mw)

    def test_answer_only_by_affected_viewer_or_main(self):
        g = _guard(time.time())
        c = self._app(g, 4)
        self.assertEqual(c.post("/api/dvr/asks/5", json={"answer": "allow", "ch": 11}).status_code, 403)
        self.assertEqual(c.post("/api/dvr/asks/5", json={"answer": "allow", "ch": 11, "v": "zz9"}).status_code, 403)
        self.assertIn(5, g.asks)
        r = c.post("/api/dvr/asks/5", json={"answer": "allow", "ch": 11, "v": "abc1"})
        self.assertEqual((r.status_code, r.json()["answer"]), (200, "allow"))
        g = _guard(time.time())
        r = self._app(g, 1).post("/api/dvr/asks/5", json={"answer": "allow"})  # main profile: as before
        self.assertEqual(r.status_code, 200)

    def test_status_poll_carries_tag(self):
        g = _guard(time.time())
        self.assertEqual(self._app(g, 1).get("/api/sync").json()["ask"], g.ask_tag())
        self.assertNotIn("ask", self._app(g, 3, kid=True).get("/api/sync").json())
        g.asks.clear()
        self.assertNotIn("ask", self._app(g, 1).get("/api/sync").json())


class SignedLink(unittest.TestCase):
    def sg(self, qs):
        return tvrows.signed_of({"query_string": qs.encode()}, "/api/vod/movies/5/play")

    def test_decoded_like_the_route(self):
        self.assertEqual(self.sg("st=abc&mode=direct"), "abc")
        self.assertIsNone(self.sg("mode=direct"))
        self.assertEqual(self.sg("st=abc&mode=direct&m%6Fde=hls"), "")  # 2nd mode after decoding: refused
        self.assertEqual(self.sg("st=abc&m%6Fde=hls"), "")
        self.assertIsNone(self.sg("%73t=abc&mode=direct"))  # not a signed link: the normal login applies
        self.assertEqual(self.sg("st=abc&st=def&mode=direct"), "")
        self.assertEqual(self.sg("st=abc&mode=dir%65ct"), "abc")
        self.assertIsNone(tvrows.signed_of({"query_string": b"st=abc&mode=direct"}, "/api/vod/movies/5/info"))


class RecRelease(unittest.TestCase):
    def test_kid_release_checked(self):
        rows = {7: {"id": 7, "kid_ok": False, "status": "completed"}}
        released = []

        async def get(rid):
            return rows.get(rid)

        async def release(k, v):
            released.append(k)

        def app(pid):
            async def mw(scope, receive, send):
                if scope["type"] == "http":
                    scope.setdefault("state", {})["profile"] = pid
                return await inner(scope, receive, send)
            inner = Starlette(routes=[Route("/api/dvr/{rid:int}/release", main.dvr_release, methods=["POST"])])
            inner.state.dvr = SimpleNamespace(get=get)
            inner.state.recvod = SimpleNamespace(release=release)
            inner.state.kids = SimpleNamespace(is_kid=lambda p: p == 3)
            return TestClient(mw)
        self.assertEqual(app(3).post("/api/dvr/7/release?v=a1").status_code, 403)
        self.assertEqual(released, [])
        self.assertEqual(app(1).post("/api/dvr/7/release?v=a1").status_code, 204)
        rows[7]["kid_ok"] = True
        self.assertEqual(app(3).post("/api/dvr/7/release?v=a1").status_code, 204)
        self.assertEqual(len(released), 2)


class ContainsRule(unittest.TestCase):
    def test_minimum(self):
        self.assertIsNone(main._rule_short("ab", "exact", None, ""))
        self.assertEqual(main._rule_short("abc", "contains", 1, "news.1").status_code, 400)
        self.assertIsNone(main._rule_short("abcd", "contains", 1, "news.1"))
        self.assertIsNone(main._rule_short("abcd", "contains", None, "news.1"))
        r = main._rule_short("abcdefg", "contains", None, "")  # every channel's guide
        self.assertEqual((r.status_code, json.loads(r.body)["code"]), (400, "short"))
        self.assertIsNone(main._rule_short("abcdefgh", "contains", None, ""))
        src = (ROOT / "backend" / "zapp" / "main.py").read_text()
        i = src.index("async def dvr_rules")
        self.assertIn("_rule_short(title, md[0], sc[0], sc[1])", src[i:i + 3000])


class IsoDates(unittest.TestCase):
    def test_extremes_are_none(self):
        for v in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00", "1960-01-01T00:00:00Z",
                  "2200-01-01T00:00:00Z", "junk", ""):
            self.assertIsNone(dvr._ts(v), v)
        self.assertEqual(dvr._ts("2026-11-28T20:00:00+00:00"), 1795896000)
        p = dvr.clean_program({"title": "X", "start_time": "0001-01-01T00:00:00+14:00",
                               "end_time": "9999-12-31T23:59:59-14:00"})
        self.assertEqual(p, {"title": "X"})


def _fp(name, default=False):
    return {"name": name, "default": default, "color": "#123456", "emoji": "", "data": {}}


class ImportMap(unittest.TestCase):
    def test_one_file_profile_per_target(self):
        rows = {1: {"name": "Home"}, 2: {"name": "Den"}}
        p = {"profiles": [_fp("Main", True), _fp("Home"), _fp("Den"), _fp("Den")], "settings": {}}
        t = state.plan(p, "all", 0, rows)["targets"]
        self.assertEqual([(pid, fp["name"]) for pid, fp in t],
                         [(1, "Main"), (None, "Home (2)"), (2, "Den"), (None, "Den (2)")])
        p = {"profiles": [_fp("A", True), _fp("B", True)], "settings": {}}  # two defaults: the 2nd is new
        self.assertEqual([pid for pid, _ in state.plan(p, "all", 0, rows)["targets"]], [1, None])
        long = "L" * 24
        t = state.plan({"profiles": [_fp("X", True), _fp(long)], "settings": {}}, "all", 0, {1: {"name": long}})
        self.assertEqual(t["targets"][1][1]["name"], "L" * 19 + " (2)")


class Reports(unittest.TestCase):
    def test_apply_undo_serialized_and_kid_group(self):
        from zapp import reports
        src = (ROOT / "backend" / "zapp" / "reports.py").read_text()
        self.assertRegex(src, r"async with request\.app\.state\.reports\.alock:.*\n\s+return await _apply\(request\)")
        self.assertRegex(src, r"async with request\.app\.state\.reports\.alock:.*\n\s+return await _undo\(request\)")
        self.assertIn('if kid and not k.live_ok(pid, ch.get("group_id")', src)
        self.assertTrue(hasattr(reports, "_apply") and hasattr(reports, "_undo"))


class ReportsKid(t139.Base):
    def test_kid_cannot_report_other_group(self):
        self.app.state.channels.by_id[10]["group_id"] = 99  # not in the kid profile's groups ([1])
        r = self.post({"cid": 10, "kind": "dead"}, x_sid=t139.USER_SID, x_pid=3)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "cid"))
        self.assertEqual(self.post({"cid": 10, "kind": "dead"}, x_sid=t139.USER_SID).status_code, 200)  # adult


class Unlink(t116.Base):
    async def test_unlink_during_refresh_stays_unlinked(self):
        self.link_now(exp=time.time() + 60)  # inside the margin: the next token() refreshes
        task = asyncio.ensure_future(self.tr.token(1))
        await asyncio.sleep(0.005)  # the refresh call is in flight (the fake answers after 20 ms)
        await self.tr.unlink(1)
        self.assertIsNone(await task)
        self.assertNotIn(1, self.tr.toks)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM scrob_tok WHERE pid = 1").fetchone())


class RuleDelete(unittest.TestCase):
    def test_skipped_row_not_put_back(self):
        d, dc = t103.mk()
        dc.progs = [t103.epg(1, "Quiz", t103.T1), t103.epg(2, "Quiz", t103.T1 + 86400)]
        a = run(d.rule_create("Quiz", "exact", "all", 1, "news.1"))
        rid = sorted(dc.recs)[0]
        run(d.tag(rid, {"status": "stopped"}, only_scheduled=True, skipped="duplicate"))
        out = run(d.rule_delete(a["rule"]["id"], upcoming=False))
        self.assertEqual((out["kept"], len(dc.recs)), (1, 1))  # the other rule row only
        self.assertTrue(all(not (r["custom_properties"].get("zapp") or {}).get("skipped") for r in dc.recs.values()))

    def _timeout_case(self, delete_runs):
        d, dc = t103.mk()
        dc.progs = [t103.epg(1, "Quiz", t103.T1)]
        a = run(d.rule_create("Quiz", "exact", "all", 1, "news.1"))
        run(d.create(1, t103.T1 + 7 * 3600, t103.T1 + 8 * 3600, dvr.clean_program(
            {"title": "Quiz", "tvg_id": "news.1", "start_time": t103.iso(t103.T1 + 7 * 3600),
             "end_time": t103.iso(t103.T1 + 8 * 3600)}), False))
        real = dc.delete

        async def slow(path, params=None, **kw):
            if path == dvr.RULES:
                if delete_runs:
                    await real(path, params=params, **kw)
                raise TimeoutError()
            return await real(path, params=params, **kw)
        dc.delete = slow
        with self.assertRaises(TimeoutError):
            run(d.rule_delete(a["rule"]["id"], upcoming=True))
        return dc

    def test_timeout_after_delete_puts_hand_row_back(self):
        dc = self._timeout_case(True)
        left = [r for r in dc.recs.values() if (r["custom_properties"].get("zapp") or {}).get("hand")]
        self.assertEqual(len(left), 1)  # the hand recording survived the lost answer

    def test_timeout_before_delete_makes_no_duplicate(self):
        dc = self._timeout_case(False)
        hand = [r for r in dc.recs.values() if (r["custom_properties"].get("zapp") or {}).get("hand")]
        self.assertEqual(len(hand), 1)
        self.assertEqual(len(dc.recs), 2)


class Image(unittest.TestCase):
    def test_licence_files_copied(self):
        s = (ROOT / "Dockerfile").read_text()
        self.assertIn("COPY LICENSE THIRD_PARTY_NOTICES.md ./", s)
        pk = json.loads((ROOT / "frontend" / "package.json").read_text())
        self.assertEqual(pk["scripts"]["test"], 'node --test "src/**/*.test.js"')


if __name__ == "__main__":
    unittest.main()
