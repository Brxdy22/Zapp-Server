"""1.1.2: Remove from Continue watching. POST /api/vod/continue/hide -> GET /api/vod/continue leaves the title out
at once (also when a list build was in flight: Playback.gen), per profile, until it is played again."""
import asyncio
import json
import tempfile
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.requests import Request

from zapp import main, stats as zstats
from zapp.playback import Playback
from zapp.sync import progress_of

from test_progress import FakeStats, ROWS, prog_value


def store():
    tmp = tempfile.TemporaryDirectory()
    st = FakeStats(Path(tmp.name) / "z.db")
    st.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    st.tasks = {}
    st._kick = types.MethodType(zstats.Stats._kick, st)  # the real background cache (TTL res = 15 s)
    pb = Playback(st)
    pb.set_aerio(progress_of(prog_value(ROWS))[1])
    return tmp, st, pb


class Routes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp, self.st, self.pb = store()
        self.state = SimpleNamespace(playback=self.pb)

    def tearDown(self):
        self.st.conn.close()
        self.tmp.cleanup()

    def req(self, path, body=b"", pid=1, method="POST", qs=b""):
        sent = False

        async def receive():
            nonlocal sent
            if sent:
                return {"type": "http.disconnect"}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        return Request({"type": "http", "method": method, "path": path, "query_string": qs,
                        "headers": [(b"content-type", b"application/json")],
                        "app": SimpleNamespace(state=self.state), "state": {"profile": pid}}, receive)

    async def hide(self, kind, i, pid=1):
        r = await main.vod_continue_hide(self.req("/api/vod/continue/hide", json.dumps({"kind": kind, "id": i}).encode(), pid))
        return r.status_code

    async def cont(self, pid=1, qs=b""):
        r = await main.vod_continue(self.req("/api/vod/continue", pid=pid, method="GET", qs=qs))
        return [(c["kind"], c.get("sid") or c["id"]) for c in json.loads(r.body)]

    async def test_hide_then_list_leaves_it_out(self):
        self.assertEqual(await self.cont(), [("movie", 101), ("episode", 9)])  # cached for 15 s from here
        self.assertEqual(await self.hide("movie", 101), 204)
        self.assertEqual(await self.cont(), [("episode", 9)])  # at once, not after the cache TTL
        self.assertEqual(await self.hide("series", 9), 204)
        self.assertEqual(await self.cont(), [])
        self.assertEqual(json.loads(self.pb.played())["m"]["101"][2], 1800)  # resume spot kept (by design)

    async def test_bad_requests(self):
        for body in (b'{"kind": "show", "id": 1}', b'{"kind": "movie", "id": true}', b'{"kind": "movie", "id": 0}',
                     b'{"kind": "movie", "id": -3}', b'{"kind": "movie", "id": "101"}', b'{"kind": "movie"}',
                     b"[]", b"not json", json.dumps({"kind": "movie", "id": 101, "x": "y" * 300}).encode()):
            r = await main.vod_continue_hide(self.req("/api/vod/continue/hide", body))
            self.assertEqual(r.status_code, 400, body[:40])
        self.assertEqual(await self.cont(), [("movie", 101), ("episode", 9)])

    async def test_per_profile_and_kid(self):
        self.pb.report("movie", 101, None, 1800.0, 6000.0, pid=2)  # profile 2 (e.g. a kid profile): own row
        self.assertEqual(await self.cont(pid=2), [("movie", 101)])
        self.assertEqual(await self.hide("movie", 101, pid=2), 204)  # no admin / grown-up gate on hide
        self.assertEqual(await self.cont(pid=2), [])
        self.assertEqual(await self.cont(pid=1), [("movie", 101), ("episode", 9)])  # profile 1 unaffected

    async def test_series_hide_covers_next_up(self):
        eps = [{"id": 201, "s": 3, "n": 18, "name": "B", "dur": 2400}, {"id": 203, "s": 3, "n": 19, "name": "C", "dur": 2500}]
        self.st.s.shows.infos[9] = (0, {"name": "Show", "eps": eps})
        self.pb.mark([("episode", 201, 9)], True)
        rows = await main.vod_continue(self.req("/api/vod/continue", method="GET"))
        nx = [c for c in json.loads(rows.body) if c["kind"] == "episode"]
        self.assertEqual((nx[0]["id"], nx[0]["next"]), (203, True))  # next up: no resume spot of its own
        self.assertEqual(await self.hide("series", 9), 204)
        self.assertEqual(await self.cont(), [("movie", 101)])

    async def test_new_report_brings_it_back(self):
        await self.hide("movie", 101)
        self.assertEqual(await self.cont(), [("episode", 9)])
        time.sleep(0.01)
        self.pb.report("movie", 101, None, 1900.0, 6000.0)  # played again
        self.assertEqual(await self.cont(), [("movie", 101), ("episode", 9)])

    async def test_hide_during_inflight_build_stays_hidden(self):
        # a list build that started before the hide used to be stored afterwards (fresh timestamp, 15 s TTL)
        orig, calls = self.pb._res_once, []

        def slow(pid=1):
            out = orig(pid)
            calls.append(1)
            if len(calls) == 1:
                self.pb.hide("movie", 101, pid)  # the hide lands while this build runs
            return out

        self.pb._res_once = slow
        self.assertEqual(await self.cont(), [("episode", 9)])
        self.assertGreaterEqual(len(calls), 2)  # built once more (next-up may rebuild too)
        self.pb._res_once = orig
        self.assertEqual(await self.cont(), [("episode", 9)])  # the cached answer is the fresh one

    async def test_gen_bumps_on_every_change(self):
        g = self.pb.gen
        self.pb.hide("movie", 101)
        self.pb.report("movie", 101, None, 1900.0, 6000.0)
        self.pb.mark([("movie", 101, None)], True)
        self.assertEqual(self.pb.gen, g + 3)


if __name__ == "__main__":
    unittest.main()
