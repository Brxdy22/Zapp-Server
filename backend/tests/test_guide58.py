"""dev58 longer EPG: chunk window rules, kid channel filter, base vs Dispatcharr chunks, LRU + TTL, the route."""
import asyncio
import datetime as dt
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import guide as G
from zapp.guide import Guide, _window, chunk_window

NOW = dt.datetime(2026, 11, 18, 4, 7, 30, tzinfo=dt.timezone.utc)


def prog(t, s, e):
    return {"title": t, "start": s, "end": e, "description": ""}


class ChunkWindow(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(chunk_window("2026-11-19T05:00:00Z", "24", NOW), ("2026-11-19T05:00:00Z", "2026-11-20T05:00:00Z"))
        # local midnight of a +05:30 zone; offset form; DST day of 25 h
        self.assertEqual(chunk_window("2026-11-18T18:30:00Z", 24, NOW)[0], "2026-11-18T18:30:00Z")
        self.assertEqual(chunk_window("2026-11-19T00:00:00-05:00", 25, NOW), ("2026-11-19T05:00:00Z", "2026-11-20T06:00:00Z"))
        # today's start, up to 26 h back
        self.assertEqual(chunk_window("2026-11-17T05:00:00Z", 24, NOW)[0], "2026-11-17T05:00:00Z")

    def test_refused(self):
        for start, h in (("x", 24), ("", 24), ("2026-11-19T05:07:00Z", 24), ("2026-11-19T05:00:30Z", 24),
                         ("2026-11-19T05:00:00Z", 0), ("2026-11-19T05:00:00Z", 27), ("2026-11-19T05:00:00Z", "a"),
                         ("2026-11-16T00:00:00Z", 24), ("2026-11-25T05:00:00Z", 24), ("2026-11-26T04:00:00Z", 1)):
            with self.assertRaises(ValueError, msg=(start, h)):
                chunk_window(start, h, NOW)


class Window(unittest.TestCase):
    def test_only_filter(self):
        d = {"1": [prog("a", "2026-11-18T03:00:00Z", "2026-11-18T05:00:00Z")],
             "2": [prog("b", "2026-11-18T04:00:00Z", "2026-11-18T06:00:00Z"), prog("c", "2026-11-18T09:00:00Z", "2026-11-18T10:00:00Z")]}
        import json
        all_ = json.loads(_window(d, "2026-11-18T04:00:00Z", "2026-11-18T08:00:00Z").raw)
        self.assertEqual(sorted(all_["channels"]), ["1", "2"])
        self.assertEqual([p["title"] for p in all_["channels"]["2"]], ["b"])
        kid = json.loads(_window(d, "2026-11-18T04:00:00Z", "2026-11-18T08:00:00Z", frozenset({"2"})).raw)
        self.assertEqual(sorted(kid["channels"]), ["2"])
        self.assertEqual(kid["start"], "2026-11-18T04:00:00Z")


class FakeDc:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.inflight = 0
        self.peak = 0

    async def get(self, path, params=None, timeout=None):
        self.calls.append(params)
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        await asyncio.sleep(0.01)
        self.inflight -= 1
        if self.fail:
            raise RuntimeError("down")
        lo = params["start"]
        data = [{"tvg_id": "t1", "title": "P " + lo, "start_time": lo, "end_time": params["end"]}]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": data})


class FakeChannels:
    async def get(self):
        return {"channels": [{"id": 1, "uuid": "u1", "tvg_id": "t1"}], "groups": []}


class Chunks(unittest.TestCase):
    def setUp(self):
        from zapp import db
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.dc = FakeDc()
        self.g = Guide(self.dc, FakeChannels(), self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def run_(self, co):
        return asyncio.run(co)

    def test_base_covers_then_fetch_cached(self):
        import json

        async def go():
            b = await self.g.body(12)
            self.assertEqual(len(self.dc.calls), 1)  # base fetch, -1 h..+26 h
            lo, hi = self.g.span
            h = (dt.datetime.fromisoformat(hi[:-1]) - dt.datetime.fromisoformat(lo[:-1])).total_seconds() / 3600
            self.assertEqual(h, 27)
            self.assertIn("1", json.loads(b.raw)["channels"])
            # inside the base span: trimmed, no Dispatcharr call
            n = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
            s = G._iso(n)
            await self.g.range_body(s, G._iso(n + dt.timedelta(hours=10)))
            self.assertEqual(len(self.dc.calls), 1)
            # a later day: one fetch, then cached (same Body object)
            d2 = G._iso(n + dt.timedelta(days=2))
            e2 = G._iso(n + dt.timedelta(days=3))
            b1, b2 = await asyncio.gather(self.g.range_body(d2, e2), self.g.range_body(d2, e2))
            self.assertEqual(len(self.dc.calls), 2)  # single flight
            self.assertIn(await self.g.range_body(d2, e2), (b1, b2))
            self.assertEqual(self.dc.calls[-1], {"start": d2, "end": e2})
            # kid body differs, same chunk data (no fetch)
            kb = await self.g.range_body(d2, e2, frozenset({"9"}))
            self.assertEqual(json.loads(kb.raw)["channels"], {})
            self.assertEqual(len(self.dc.calls), 2)
            # TTL over: fetched again; Dispatcharr down: stale kept
            k = (d2, e2)
            self.g.chunks.put(k, (self.g.chunks.get(k)[0], time.time() - G.CHUNK_TTL - 1))
            self.dc.fail = True
            stale = await self.g.range_body(d2, e2)
            self.assertIn("1", json.loads(stale.raw)["channels"])
            self.assertEqual(len(self.dc.calls), 3)
            await self.g.range_body(d2, e2)  # backing off: no new call
            self.assertEqual(len(self.dc.calls), 3)
            # EPG changed on Dispatcharr (dwatch): chunks dropped
            self.dc.fail = False
            await self.g.refresh()
            self.assertEqual(len(self.g.chunks), 0)
            # many days in parallel: never two Dispatcharr calls at once
            self.dc.peak = 0
            await asyncio.gather(*(self.g.range_body(G._iso(n + dt.timedelta(days=i)), G._iso(n + dt.timedelta(days=i + 1)))
                                   for i in range(2, 6)))
            self.assertEqual(self.dc.peak, 1)
            # LRU cap
            for i in range(12):
                await self.g.range_body(G._iso(n + dt.timedelta(days=2, hours=i)), G._iso(n + dt.timedelta(days=3, hours=i)))
            self.assertLessEqual(len(self.g.chunks), 8)

        self.run_(go())

    def test_no_chunk_and_down_raises(self):
        async def go():
            await self.g.body(12)
            self.dc.fail = True
            n = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
            with self.assertRaises(RuntimeError):
                await self.g.range_body(G._iso(n + dt.timedelta(days=3)), G._iso(n + dt.timedelta(days=4)))

        self.run_(go())


class FakeGuide:
    def __init__(self):
        self.asked = []

    async def body(self, hours, only=None):
        from zapp.body import Body
        self.asked.append(("rel", hours, only))
        return Body({"k": "rel"})

    async def range_body(self, lo, hi, only=None):
        from zapp.body import Body
        self.asked.append(("abs", lo, hi, only))
        return Body({"k": "abs"})


class Route(unittest.TestCase):
    KEYS = ("db", "settings", "auth", "profiles", "guide", "kids", "hidden", "channels")

    def setUp(self):
        from starlette.testclient import TestClient
        from zapp import auth, db, main, profiles
        from zapp.hidden import Hidden
        from zapp.settings import Settings

        self.main = main
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = c
        st.settings = Settings(c)
        st.auth = auth.Auth(c, required=False)
        st.profiles = profiles.Profiles(c)
        st.guide = self.fg = FakeGuide()
        st.channels = SimpleNamespace(get=self._chans)
        st.hidden = Hidden(c)
        self.c = TestClient(main.app)

    async def _chans(self):
        return self.data

    data = {"channels": [{"id": 1, "group_id": 5}, {"id": 2, "group_id": 6}], "groups": [{"id": 5}, {"id": 6}]}

    def tearDown(self):
        for k in self.KEYS:
            if hasattr(self.main._inner.state, k):
                delattr(self.main._inner.state, k)
        self.main._kid_only.clear()
        self.conn.close()
        self.tmp.cleanup()

    def test_shapes(self):
        self.assertEqual(self.c.get("/api/guide").json(), {"k": "rel"})
        self.c.get("/api/guide?hours=99")
        self.c.get("/api/guide?hours=x")
        self.assertEqual([a[1] for a in self.fg.asked], [12, 26, 12])
        n = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
        r = self.c.get("/api/guide", params={"start": G._iso(n), "hours": "24"})
        self.assertEqual(r.json(), {"k": "abs"})
        self.assertEqual(self.fg.asked[-1], ("abs", G._iso(n), G._iso(n + dt.timedelta(hours=24)), None))
        self.assertIn("etag", r.headers)
        for bad in ({"start": G._iso(n), "hours": "40"}, {"start": "soon", "hours": "24"},
                    {"start": G._iso(n + dt.timedelta(days=9)), "hours": "24"}):
            self.assertEqual(self.c.get("/api/guide", params=bad).status_code, 400, bad)

    def test_kid_only(self):
        from zapp import kids
        k = self.main._inner.state.kids = self.main._inner.state.hidden.kids = kids.Kids(self.conn)
        self.assertEqual(self.c.get("/api/guide?hours=12").status_code, 200)
        self.assertEqual(self.fg.asked[-1], ("rel", 12, None))  # adult: shared body
        k._put(1, {"groups": [6]})  # the default profile made a kid profile: only group 6
        self.assertEqual(self.c.get("/api/guide?hours=12").status_code, 200)
        self.assertEqual(self.fg.asked[-1], ("rel", 12, frozenset({"2"})))


if __name__ == "__main__":
    unittest.main()
