"""0.6-dev106 P2 DVR robustness: (1) slot held from the T-90 "ok" until the row shows recording / fails / start +
RESERVE: live cold starts and new VOD plays on that account are refused meanwhile, memory only; (2) kid mark PATCH:
refused while recording / finished, no write when already so, start / end sent shifted back by the DVR offsets so a
`program` row keeps its window, fresh row read after a Dispatcharr offsets read; (3) Dispatcharr client: N parallel
401s = one login, login timeout, calls queued behind a failed / slow login fail fast. Fake Dispatcharr, fake clock,
no network, account ids only."""
import asyncio
import copy
import json
import time
import unittest
from types import SimpleNamespace

import httpx

from zapp import dispatcharr as zdc, dvr, dvrslots, main
from zapp.dispatcharr import Dispatcharr
from zapp.vod import SourceBusy

import test_dvr97 as t97
import test_vodmulti as tvm
from test_dvr97 import A, B, T0, Clock, chan, job, run
from test_setup73 import tok

# account B (limit 2): one outside viewer on u60, the recording on channel 40 at T0
CH = {**t97.CHANS, 60: chan("u60", "Docs Two", B), 70: chan("u70", "Docs Three", B)}
ONE_B = {"channels": [{"channel_id": "u60", "m3u_profile_id": 52, "channel_name": "Docs Two"}]}


class Hold(unittest.TestCase):
    def mk(self):
        self.clock = Clock(T0 - 300)
        g, d, dc, dropped, jobs = t97.setup(CH, copy.deepcopy(ONE_B), {}, self.clock)
        self.rid = dc.add(40, T0, T0 + 1800, "scheduled", program={"title": "Match"})
        return g, d, dc

    def tick(self, g, t):
        self.clock.t = t
        return run(g.tick(t))

    def test_ok_at_t90_holds_slot_live_and_vod_refused(self):
        g, d, dc = self.mk()
        self.assertIsNone(run(g.blocker(70, "v9", T0 - 300)))  # nothing held yet
        self.tick(g, T0 - 90)
        self.assertEqual(g.decisions[-1]["decision"], "allow")
        self.assertIn(self.rid, g.reserved)
        want = {"rec": self.rid, "title": "Match"}
        self.assertEqual(run(g.blocker(70, "v9", T0 - 60)), want)  # cold live start on B: refused
        self.assertEqual(run(g.vod_blocker(B, T0 - 60)), want)  # new VOD play on B: refused
        self.assertIsNone(run(g.vod_blocker(A, T0 - 60)))  # another account: free
        self.assertIsNone(run(g.blocker(40, "v9", T0 - 60)))  # the recording's own channel: shared
        self.assertEqual(run(g.blocker(70, "v9", T0 + 30)), want)  # start passed, row not recording yet: still held

    def test_hold_released_when_recording_shows(self):
        g, d, dc = self.mk()
        self.tick(g, T0 - 90)
        dc.recs[self.rid]["custom_properties"]["status"] = "recording"
        dc.status["channels"].append({"channel_id": "u40", "m3u_profile_id": 52, "channel_name": "Docs"})
        g.srcinfo = None
        run(d.list())
        self.assertIsNone(run(g.vod_blocker(B, T0 + 10)))
        self.assertNotIn(self.rid, g.reserved)
        # from now on the running recording counts itself (Dispatcharr's status): the cold start is still refused
        self.assertEqual(run(g.blocker(70, "v9", T0 + 10)), {"rec": self.rid, "title": "Match"})

    def test_hold_released_on_failure_or_reserve(self):
        g, d, dc = self.mk()
        self.tick(g, T0 - 90)
        dc.recs[self.rid]["custom_properties"]["status"] = "failed"
        run(d.list())
        self.assertIsNone(run(g.blocker(70, "v9", T0 + 5)))
        self.assertEqual(g.reserved, {})
        g, d, dc = self.mk()
        self.tick(g, T0 - 90)
        self.assertIn(self.rid, g.reserved)
        self.tick(g, T0 + dvrslots.RESERVE + 1)  # still "scheduled" in the list: RESERVE ran out
        self.assertEqual(g.reserved, {})
        g.forget(self.rid)  # no-op once gone
        g, d, dc = self.mk()
        self.tick(g, T0 - 90)
        g.forget(self.rid)  # stopped / deleted through Zapp
        self.assertEqual(g.reserved, {})

    def test_no_hold_no_call_and_guard_off(self):
        g, d, dc = self.mk()

        async def boom():
            raise AssertionError("usage read without a hold")

        g.usage = boom
        self.assertIsNone(run(g.vod_blocker(B, T0 - 60)))  # memory only
        g, d, dc = self.mk()
        g.settings.s["dvrGuard"] = False
        self.tick(g, T0 - 90)
        self.assertEqual(g.reserved, {})  # dry run holds nothing
        self.assertIsNone(run(g.vod_blocker(B, T0 - 60)))

    def test_own_tile_zap_not_refused(self):
        # the outside viewer is this tile's own Zapp job (v1): zapping away frees its slot, no refusal
        g, d, dc = self.mk()
        g.live.jobs["u60"] = job("Docs Two", "v1")
        self.tick(g, T0 - 90)
        self.assertIsNone(run(g.blocker(70, "v1", T0 - 60)))
        self.assertEqual(run(g.blocker(70, "v9", T0 - 60)), {"rec": self.rid, "title": "Match"})

    def test_blocker_perf_with_hold(self):
        g, d, dc = self.mk()
        self.tick(g, T0 - 90)
        run(g.blocker(70, "v9", T0 - 60))  # warm the channel cache
        t = time.perf_counter()
        for _ in range(200):
            run(g.vod_blocker(B, T0 - 60))
        self.assertLess((time.perf_counter() - t) * 1000 / 200, 5)


class VodRoom(unittest.TestCase):
    def test_held_account_moves_or_busy(self):
        async def f(v, s):
            held = {1}

            async def vb(a):
                return {"rec": 7, "title": "Match"} if a in held else None

            v.guard = SimpleNamespace(vod_blocker=vb)
            await v.room(5, "a")  # account 1 held for a recording: the new play moves to account 2
            self.assertEqual(v.meta[5][1]["account"], 2)
            await v.source(5, "a")
            held.add(2)
            await v.room(5, "a")  # already playing: never refused
            with self.assertRaises(SourceBusy) as e:
                await v.room(6, "b")
            self.assertEqual(e.exception.rec, {"rec": 7, "title": "Match"})
            held.clear()
            await v.room(6, "b")  # hold gone: plays as before

        tvm.run(f)

    def test_guard_slow_unchanged(self):
        async def f(v, s):
            async def vb(a):
                raise RuntimeError("down")

            v.guard = SimpleNamespace(vod_blocker=vb)
            await v.room(5, "a")
            self.assertEqual(v.meta[5][1]["account"], 1)

        tvm.run(f)

    def test_busy_body_names_recording(self):
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))  # no kid profiles: the title shows
        r = main._busy(2, {"rec": 7, "title": "Match"}, req)
        self.assertEqual((r.status_code, json.loads(r.body)),
                         (503, {"error": "source busy", "reason": "busy", "account": 2, "rec": 7, "title": "Match"}))
        self.assertNotIn(b"rec", main._busy(2).body)


class OffD(t97.FakeD):
    """Dispatcharr with DVR offsets: a PATCH carrying custom_properties.program re-applies them (its serializer)."""

    def __init__(self, *a, pre=5, post=10, **kw):
        super().__init__(*a, **kw)
        self.pre, self.post = pre, post
        self.core_reads = 0
        self.on_core = None

    async def get_json(self, path, **kw):
        if path == dvr.CORE:
            self.core_reads += 1
            if self.on_core:
                self.on_core()
            return [{"key": "dvr_settings", "value": {"pre_offset_minutes": self.pre, "post_offset_minutes": self.post}}]
        return await super().get_json(path, **kw)

    async def patch(self, path, json=None, **kw):
        r = self.recs.get(self._id(path))
        s = dvr._ts(json.get("start_time") or r["start_time"])
        e = dvr._ts(json.get("end_time") or r["end_time"])
        out = await super().patch(path, json=json, **kw)
        if isinstance((json.get("custom_properties") or {}).get("program"), dict):
            r["start_time"], r["end_time"] = dvr.iso(s - 60 * self.pre), dvr.iso(e + 60 * self.post)
        return out


class Kid(unittest.TestCase):
    def mk(self, **kw):
        dc = OffD(**kw)
        return dvr.Dvr(dc, "/nonexistent", ttl=0), dc

    def patches(self, dc):
        return [c for c in dc.calls if c[0] == "PATCH"]

    def test_refused_while_recording_and_finished(self):
        d, dc = self.mk()
        now = int(time.time())
        for st, s, e, why in (("recording", now - 60, now + 600, "recording"),
                              ("scheduled", now - 5, now + 600, "recording"),  # start passed, not marked yet
                              ("completed", now - 900, now - 60, "finished"),
                              (None, now - 900, now - 60, "finished")):
            rid = dc.add(1, s, e, st, program={"title": "X"})
            with self.assertRaises(dvr.DvrError) as x:
                run(d.tag(rid, kid=True, kid_ok=True))
            self.assertEqual((x.exception.status, x.exception.reason), (409, why), st)
        self.assertEqual(self.patches(dc), [])

    def test_window_kept_with_program_and_offsets(self):
        d, dc = self.mk()
        rid = dc.add(1, T0, T0 + 1800, "scheduled", program={"title": "Match"}, zapp={"hand": True})
        row = run(d.tag(rid, kid=True, kid_ok=True))
        body = self.patches(dc)[-1][2]
        self.assertEqual((body["start_time"], body["end_time"]), (dvr.iso(T0 + 300), dvr.iso(T0 + 1800 - 600)))
        self.assertEqual(body["custom_properties"]["program"], {"title": "Match"})  # PATCH replaces the dict
        self.assertNotIn("file_path", body["custom_properties"])
        self.assertEqual((dc.recs[rid]["start_time"], dc.recs[rid]["end_time"]), (dvr.iso(T0), dvr.iso(T0 + 1800)))
        self.assertTrue(row["kid_ok"])
        self.assertEqual(dc.recs[rid]["custom_properties"]["zapp"], {"hand": True, "kid_ok": True})

    def test_no_offsets_no_times_and_no_program_no_read(self):
        d, dc = self.mk(pre=0, post=0)
        rid = dc.add(1, T0, T0 + 1800, "scheduled", program={"title": "Match"})
        run(d.tag(rid, kid=True, kid_ok=True))
        self.assertNotIn("start_time", self.patches(dc)[-1][2])
        d, dc = self.mk()
        rid = dc.add(1, T0, T0 + 1800, "scheduled")  # manual row: no program, offsets never apply
        run(d.tag(rid, kid=True, kid_ok=True))
        self.assertEqual(dc.core_reads, 0)
        self.assertEqual(set(self.patches(dc)[-1][2]), {"custom_properties"})

    def test_same_mark_no_write(self):
        d, dc = self.mk()
        rid = dc.add(1, T0, T0 + 1800, "scheduled", zapp={"kid_ok": True})
        row = run(d.tag(rid, kid=True, kid_ok=True))
        self.assertEqual(self.patches(dc), [])
        self.assertTrue(row["kid_ok"])

    def test_fresh_read_after_offsets_read(self):
        # Dispatcharr writes its own counts while Zapp reads the offsets: the PATCH is built from the fresh row
        d, dc = self.mk()
        rid = dc.add(1, T0, T0 + 1800, "scheduled", program={"title": "Match"})
        dc.on_core = lambda: dc.recs[rid]["custom_properties"].update(bytes_written=123, comskip={"status": "x"})
        run(d.tag(rid, kid=True, kid_ok=True))
        cp = self.patches(dc)[-1][2]["custom_properties"]
        self.assertEqual((cp["bytes_written"], cp["comskip"]), (123, {"status": "x"}))
        n = dc.core_reads
        rid2 = dc.add(1, T0, T0 + 1800, "scheduled", program={"title": "Two"})
        run(d.tag(rid2, kid=True, kid_ok=True))
        self.assertEqual(dc.core_reads, n)  # cached offsets: no second read

    def test_offsets_read_failure_keeps_last(self):
        d, dc = self.mk()

        async def bad(path, **kw):
            raise httpx.ConnectError("x")

        dc.get_json = bad
        self.assertEqual(run(d.offsets()), (0, 0))

    def test_route_409_reason(self):
        r = main._dvr_err(dvr.DvrError(409, "recording in progress: change it after it ends", "recording"))
        self.assertEqual((r.status_code, json.loads(r.body)["reason"]), (409, "recording"))
        self.assertNotIn(b"reason", main._dvr_err(dvr.DvrError(404, "recording not found")).body)


def mk(handler):
    return Dispatcharr("http://dc", "svc", "svc-pass", transport=httpx.MockTransport(handler))


class Auth401(unittest.IsolatedAsyncioTestCase):
    async def test_parallel_401_one_login(self):
        st = {"valid": set(), "logins": 0, "n": 0}

        async def h(req):
            if req.url.path == "/api/accounts/token/":
                st["logins"] += 1
                st["n"] += 1
                await asyncio.sleep(0.02)
                t = tok() + str(st["n"])
                st["valid"] = {t}
                return httpx.Response(200, json={"access": t, "refresh": "r"})
            await asyncio.sleep(0.01)
            if req.headers.get("authorization", "")[7:] in st["valid"]:
                return httpx.Response(200, json=[])
            return httpx.Response(401, json={"detail": "expired"})

        dc = mk(h)
        await dc.get_json("/api/x/")
        self.assertEqual(st["logins"], 1)
        st["valid"] = set()  # Dispatcharr dropped the token (restart / secret change)
        rs = await asyncio.gather(*[dc.get(f"/api/x/{i}/") for i in range(12)])
        self.assertEqual([r.status_code for r in rs], [200] * 12)
        self.assertEqual(st["logins"], 2)  # one re-login for all twelve
        await dc.close()

    async def test_login_timeout(self):
        seen = {}

        def h(req):
            if req.url.path.startswith("/api/accounts/token/"):
                seen[req.url.path] = req.extensions.get("timeout")
                return httpx.Response(200, json={"access": tok(), "refresh": "r"})
            return httpx.Response(200, json=[])

        dc = mk(h)
        await dc.token()
        self.assertEqual(seen["/api/accounts/token/"]["read"], zdc.LOGIN_TIMEOUT)
        self.assertLessEqual(zdc.LOGIN_TIMEOUT, 10)
        dc._exp = time.time() + 10  # near expiry: refresh, same timeout
        await dc.token()
        self.assertEqual(seen["/api/accounts/token/refresh/"]["read"], zdc.LOGIN_TIMEOUT)
        await dc.close()

    async def test_failed_login_queued_calls_fail_fast(self):
        st = {"logins": 0}

        async def h(req):
            if req.url.path == "/api/accounts/token/":
                st["logins"] += 1
                await asyncio.sleep(0.05)
                return httpx.Response(503, json={})
            return httpx.Response(200, json=[])

        dc = mk(h)
        t = time.perf_counter()
        rs = await asyncio.gather(*[dc.get("/api/x/") for _ in range(8)], return_exceptions=True)
        self.assertTrue(all(isinstance(r, httpx.HTTPStatusError) for r in rs), rs)
        self.assertEqual(st["logins"], 1)  # the queued ones got the same answer, no login each
        self.assertLess(time.perf_counter() - t, 0.5)
        await dc.close()

    async def test_slow_login_waiters_time_out_good_token_never_waits(self):
        old = zdc.LOCK_WAIT
        zdc.LOCK_WAIT = 0.05
        try:
            async def h(req):
                if req.url.path == "/api/accounts/token/":
                    await asyncio.sleep(0.3)
                    return httpx.Response(200, json={"access": tok(), "refresh": "r"})
                return httpx.Response(200, json=[])

            dc = mk(h)
            first = asyncio.create_task(dc.token())
            await asyncio.sleep(0.01)
            with self.assertRaises(httpx.ConnectTimeout):
                await dc.get("/api/x/")
            self.assertTrue(await first)
            await dc._lock.acquire()  # a login running elsewhere: a call with a good token does not wait for it
            try:
                r = await asyncio.wait_for(dc.get("/api/x/"), 0.2)
                self.assertEqual(r.status_code, 200)
            finally:
                dc._lock.release()
            await dc.close()
        finally:
            zdc.LOCK_WAIT = old


if __name__ == "__main__":
    unittest.main()
