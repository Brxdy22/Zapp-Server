"""dev136 title page pre-warm: Vod.warm (skips: cached / busy / held / full / gap / room unknown), one at a time,
replace + cancel (ffprobe killed, session dropped, GAP marked), a play joins the running probe (one probe, one
session, owned by the player), no source fallback for a warm alone, Guard.vod_room, the /warm route."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zapp import db, dvrslots
from zapp import main as zmain
from zapp import vod as zvod

PROBE = {"format": {"format_name": "mov,mp4", "duration": "100", "bit_rate": "8000000"}, "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "width": 1920, "height": 1080},
    {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": 2}]}


class FakeSrc:
    made = []

    def __init__(self, dc, key, movie, rel, v=""):
        self.mid, self.v, self.name = key, v, movie.get("name") or str(key)
        self.account, self.actual, self.status = rel.get("account"), None, None
        self.closed, self.opens, self.stopped = False, 1, False
        FakeSrc.made.append(self)

    async def stop(self):
        self.closed = self.stopped = True

    async def _drop_cur(self):
        pass


class Rig:
    """A Vod whose probe opens a FakeSrc through the real source() and waits on `gate` before answering."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        v = self.v = zvod.Vod(None, self.conn, Path(self.tmp.name) / "vod", 0)
        v.Src = FakeSrc
        FakeSrc.made = []
        self.gate = asyncio.Event()
        self.probes = []
        self.fail = False

        async def meta(mid):
            return {"name": f"T{mid}"}, {"account": 1, "ext": "mp4"}

        async def probe(mid, vv=""):
            self.probes.append((mid, vv))
            src = await v.source(mid, vv)
            await self.gate.wait()
            await src._drop_cur()
            if self.fail:
                raise RuntimeError("probe failed: x")
            m, rel = await v._meta(mid)
            return v._probed(mid, m, rel, PROBE, time.time())

        v._meta, v._probe = meta, probe

    def close(self):
        self.v.reaper.cancel()
        self.conn.close()
        self.tmp.cleanup()


def run(coro_fn):
    async def go():
        r = Rig()
        try:
            return await coro_fn(r)
        finally:
            r.close()

    return asyncio.run(go())


async def settle(n=5):
    for _ in range(n):
        await asyncio.sleep(0)


class Skips(unittest.TestCase):
    def test_cached_no_lookup(self):
        async def go(r):
            r.v._probed(5, {"name": "T5"}, {"account": 1}, PROBE, time.time())
            r.v._meta = mock.AsyncMock(side_effect=AssertionError("no lookup for a cached title"))
            return await r.v.warm(5)

        self.assertEqual(run(go), "cached")

    def test_busy_vod_live_recording_peer(self):
        async def go(r):
            out = []
            await r.v.source(9, "")  # another title plays
            out.append(await r.v.warm(5))
            await r.v._stop(9, "x")
            r.v.idle = lambda: False  # live job / recording (main's hook)
            out.append(await r.v.warm(5))
            r.v.idle = None
            r.v.peers = [SimpleNamespace(jobs={"r1": object()}, opening={}, sources={})]  # a recording plays
            out.append(await r.v.warm(5))
            r.v.peers = []
            out.append(r.v.warming)
            return out

        self.assertEqual(run(go), ["busy", "busy", "busy", None])

    def test_held_full_gap_room(self):
        async def go(r):
            out = []
            r.v.meta[5] = ({"name": "T5"}, {"account": 1})
            r.v.down[(5, 1)] = [1, time.time() + 30, 503]
            out.append(await r.v.warm(5))
            r.v.down.clear()
            r.v.guard = SimpleNamespace(vod_blocker=mock.AsyncMock(return_value={"rec": 1, "title": "x"}))
            out.append(await r.v.warm(5))  # a slot held for a recording
            r.v.guard = SimpleNamespace(vod_blocker=mock.AsyncMock(return_value=None),
                                        vod_room=mock.AsyncMock(return_value=False))
            out.append(await r.v.warm(5))  # other clients fill the account
            r.v.guard.vod_room = mock.AsyncMock(side_effect=RuntimeError("down"))
            out.append(await r.v.warm(5))  # unknown: never open
            r.v.guard = None
            out.append(len(FakeSrc.made))  # no session was ever opened
            return out

        self.assertEqual(run(go), ["held", "full", "full", "full", 0])


class Flow(unittest.TestCase):
    def test_warm_probes_then_drops(self):
        async def go(r):
            t = await r.v.warm(5)
            self.assertIsInstance(t, asyncio.Task)
            await settle()
            self.assertEqual(len(r.v.sources), 1)
            r.gate.set()
            st = await t
            cached = r.v._probed_ok(5)
            return st, cached, dict(r.v.sources), FakeSrc.made[0].stopped, 1 in r.v.closed_at, r.v.warming

        st, cached, srcs, stopped, gap, w = run(go)
        self.assertEqual((st, cached, srcs, stopped, gap, w), ("ok", True, {}, True, True, None))

    def test_same_title_joins_running(self):
        async def go(r):
            a = await r.v.warm(5)
            b = await r.v.warm(5)
            r.gate.set()
            await a
            return a is b, len(r.probes)

        self.assertEqual(run(go), (True, 1))

    def test_play_joins_one_probe_one_session(self):
        async def go(r):
            t = await r.v.warm(5)
            await settle()
            play = asyncio.create_task(r.v.info(5, v="pv"))
            await settle()
            self.assertTrue(r.v.warming["claimed"])
            self.assertFalse(r.v.unwarm("page left", 5))  # joined: never cancelled
            r.gate.set()
            res = await play
            st = await t
            src = r.v.session(5, "pv")
            return (st, res["id"], len(r.probes), len(FakeSrc.made), src is FakeSrc.made[0], src.stopped,
                    r.v.owner.get(5), r.v._sk(5, "pv"))

        self.assertEqual(run(go), ("ok", 5, 1, 1, True, False, "pv", 5))

    def test_cancel_drops_session_and_probe(self):
        async def go(r):
            t = await r.v.warm(5)
            await settle()
            self.assertTrue(r.v.unwarm("page left", 5))
            await asyncio.wait({t})
            return (t.cancelled(), dict(r.v.sources), FakeSrc.made[0].stopped, dict(r.v.probing), r.v.warming,
                    1 in r.v.closed_at)

        self.assertEqual(run(go), (True, {}, True, {}, None, True))  # GAP marked: the next open waits

    def test_gap_waits_not_opens(self):
        async def go(r):
            r.v.closed_at[1] = time.time()  # the provider still holds the last close
            t = await r.v.warm(5)
            await settle()
            early = len(FakeSrc.made)  # source() sleeps the GAP first: nothing opened yet
            self.assertTrue(r.v.unwarm("page left", 5))  # cancellable inside the wait
            await asyncio.wait({t})
            return early, len(FakeSrc.made), t.cancelled(), dict(r.v.opening), r.v.owner

        self.assertEqual(run(go), (0, 0, True, {}, {}))

    def test_unwarm_other_title_noop(self):
        async def go(r):
            t = await r.v.warm(5)
            no = r.v.unwarm("x", 6)
            r.gate.set()
            return no, await t

        self.assertEqual(run(go), (False, "ok"))

    def test_new_title_replaces_old(self):
        async def go(r):
            a = await r.v.warm(5)
            await settle()
            FakeSrc.made[0].opens = 0  # never reached the provider: no GAP wait for the next one (see GapWait)
            b = await r.v.warm(6)
            self.assertTrue(a.cancelled())
            self.assertIsInstance(b, asyncio.Task)
            self.assertEqual(r.v.warming["mid"], 6)
            r.gate.set()
            return await b, FakeSrc.made[0].stopped, r.v._probed_ok(5), r.v._probed_ok(6)

        self.assertEqual(run(go), ("ok", True, False, True))

    def test_play_of_other_title_cancels(self):
        async def go(r):
            t = await r.v.warm(5)
            await settle()
            p = asyncio.create_task(r.v.info(6, v="pv"))
            await asyncio.wait({t})
            r.gate.set()
            await p
            return t.cancelled(), FakeSrc.made[0].stopped

        self.assertEqual(run(go), (True, True))

    def test_failed_warm_no_fallback(self):
        async def go(r):
            r.v.fallback = mock.AsyncMock(return_value=True)
            r.fail = True
            t = await r.v.warm(5)
            r.gate.set()
            return await t, r.v.fallback.await_count, dict(r.v.sources)

        self.assertEqual(run(go), ("failed", 0, {}))


class FfprobeCancel(unittest.TestCase):
    def test_cancel_kills_ffprobe(self):
        killed = []

        class P:
            returncode = None

            async def communicate(self):
                await asyncio.sleep(60)

            def kill(self):
                killed.append(1)

        async def go():
            tmp = tempfile.TemporaryDirectory()
            conn = db.connect(Path(tmp.name))
            v = zvod.Vod(None, conn, Path(tmp.name) / "vod", 0)
            src = FakeSrc(None, 5, {"name": "x"}, {"account": 1})

            async def exec_(*a, **kw):
                return P()

            try:
                with mock.patch.object(zvod.asyncio, "create_subprocess_exec", exec_):
                    t = asyncio.create_task(v._ffprobe(5, src, "http://x", []))
                    await settle()
                    t.cancel()
                    await asyncio.wait({t})
                return t.cancelled(), dict(v.procs)
            finally:
                v.reaper.cancel()
                conn.close()
                tmp.cleanup()

        self.assertEqual(asyncio.run(go()), (True, {}))
        self.assertEqual(killed, [1])


class GuardRoom(unittest.TestCase):
    def guard(self, on=True, slots=None, dl=None):
        st = SimpleNamespace(get=lambda: {"settings": {"dvrGuard": on, "dvrSlots": slots or {}}})
        g = dvrslots.Guard(None, SimpleNamespace(rows=[]), live=SimpleNamespace(jobs={}),
                           sources=SimpleNamespace(limits=dl or {}, limit=lambda a: None), settings=st)
        return g

    def test_off_or_no_limit_no_call(self):
        async def go():
            g = self.guard(on=False, slots={"1": 1})
            g.usage = mock.AsyncMock(side_effect=AssertionError("no call"))
            a = await g.vod_room(1)
            g2 = self.guard()
            g2.usage = mock.AsyncMock(side_effect=AssertionError("no call"))
            return a, await g2.vod_room(1)

        self.assertEqual(asyncio.run(go()), (True, True))

    def test_full_and_free(self):
        async def go():
            g = self.guard(slots={"1": 1})
            g.usage = mock.AsyncMock(return_value={"live": {"u1": 1}, "zapp": set(), "vod": {}, "names": {}})
            full = await g.vod_room(1)
            g.usage = mock.AsyncMock(return_value={"live": {}, "zapp": set(), "vod": {}, "names": {}})
            free = await g.vod_room(1)
            g.usage = mock.AsyncMock(return_value={"live": {}, "zapp": set(), "vod": {1: 1}, "names": {}})
            vodfull = await g.vod_room(1)
            return full, free, vodfull

        self.assertEqual(asyncio.run(go()), (False, True, False))


class Route(unittest.TestCase):
    def test_routes_and_gate(self):
        paths = {r.path: r.methods for r in zmain._inner.routes if hasattr(r, "methods")}
        for p in ("/api/vod/movies/{mid:int}/warm", "/api/vod/episodes/{eid:int}/warm"):
            self.assertIn(p, paths)
            self.assertTrue({"GET", "DELETE"} <= set(paths[p]))
        st = SimpleNamespace(live=SimpleNamespace(jobs={}), dvr=SimpleNamespace(rows=[{"status": "done"}]))
        self.assertTrue(zmain._quiet_rest(st))
        st.live.jobs = {"u": 1}
        self.assertFalse(zmain._quiet_rest(st))
        st.live.jobs = {}
        st.dvr.rows = [{"status": "recording"}]
        self.assertFalse(zmain._quiet_rest(st))

    def req(self, vod, method="GET", receive=None):
        async def rcv():
            return {"type": "http.disconnect"}

        return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(vod=vod)), method=method,
                               path_params={"mid": 5}, query_params={}, receive=receive or rcv)

    def test_skip_answer_delete_and_abort(self):
        async def go():
            out = []
            vod = SimpleNamespace(warm=mock.AsyncMock(return_value="cached"), unwarm=mock.Mock(return_value=True))
            r = await zmain.vod_warm(self.req(vod))
            out.append((r.status_code, json.loads(r.body)))
            r = await zmain.vod_warm(self.req(vod, "DELETE"))
            out.append((r.status_code, vod.unwarm.call_args.args))
            never = asyncio.get_running_loop().create_task(asyncio.sleep(60))
            vod.warm = mock.AsyncMock(return_value=never)
            vod.unwarm.reset_mock()
            r = await zmain.vod_warm(self.req(vod))  # the client aborted: the warm is cancelled
            out.append((r.status_code, vod.unwarm.call_args.args))
            never.cancel()

            async def done():
                return "ok"

            t = asyncio.get_running_loop().create_task(done())

            async def hang():
                await asyncio.sleep(60)

            vod.warm = mock.AsyncMock(return_value=t)
            r = await zmain.vod_warm(self.req(vod, receive=hang))
            out.append((r.status_code, json.loads(r.body)))
            return out

        self.assertEqual(asyncio.run(go()), [(200, {"warm": "cached"}), (204, ("page left", 5)),
                                             (204, ("page left", 5)), (200, {"warm": "ok"})])


if __name__ == "__main__":
    unittest.main()
