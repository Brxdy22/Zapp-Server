"""dev107 (P3): guide grid body without descriptions, lazy description lookup (+ route, record fill), Today body in
5 min steps, body memo a bounded LRU, old data's offset view dropped on refresh."""
import asyncio
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import guide as G
from zapp.guide import Guide, _window, body_window

UTC = dt.timezone.utc


def prog(t, s, e, d=""):
    return {"title": t, "start": s, "end": e, "description": d}


def big(n_ch=300, per=30, dlen=300):
    """A guide like a real one: n_ch channels, per programmes each, descriptions dlen chars."""
    t0 = dt.datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
    out = {}
    for c in range(n_ch):
        out[str(c + 1)] = [prog(f"Show {c} {i}", G._iso(t0 + dt.timedelta(hours=i)), G._iso(t0 + dt.timedelta(hours=i + 1)),
                                ("Plot of the episode " * 20)[:dlen]) for i in range(per)]
    return out


class Body(unittest.TestCase):
    def test_no_description_in_grid(self):
        d = {"1": [prog("a", "2026-11-18T03:00:00Z", "2026-11-18T05:00:00Z", "long text")]}
        b = json.loads(_window(d, "2026-11-18T04:00:00Z", "2026-11-18T08:00:00Z").raw)
        self.assertEqual(b["channels"]["1"], [{"title": "a", "start": "2026-11-18T03:00:00Z", "end": "2026-11-18T05:00:00Z"}])
        self.assertEqual(d["1"][0]["description"], "long text")  # base data untouched (lookup reads it)

    def test_size_halved(self):
        d = big(dlen=150)  # a typical EPG line or two
        lo, hi = "2026-11-28T00:00:00Z", "2026-11-29T06:00:00Z"
        new = _window(d, lo, hi)
        old = json.dumps({"start": lo, "end": hi, "channels": d}, ensure_ascii=False, separators=(",", ":")).encode()
        import gzip
        print(f"\nguide body 300 ch x 30: raw {len(old)} -> {len(new.raw)} B, gz {len(gzip.compress(old, 6))} -> {len(new.gz)} B")
        self.assertLess(len(new.raw), len(old) * 0.6)

    def test_body_window_steps(self):
        for m in range(0, 60):
            now = dt.datetime(2026, 11, 28, 10, m, 31, tzinfo=UTC)
            lo, hi = body_window(now, 12)
            exact_lo, exact_hi = now.replace(second=0) - dt.timedelta(hours=1), now.replace(second=0) + dt.timedelta(hours=12)
            self.assertLessEqual(lo, G._iso(exact_lo))  # covers the per-minute window
            self.assertGreaterEqual(hi, G._iso(exact_hi))
            self.assertEqual(lo, body_window(now.replace(minute=m - m % 5, second=0), 12)[0])  # one body per 5 min
        self.assertEqual(body_window(dt.datetime(2026, 11, 28, 10, 7, tzinfo=UTC), 2),
                         ("2026-11-28T09:05:00Z", "2026-11-28T12:10:00Z"))


class FakeDc:
    def __init__(self):
        self.calls = 0

    async def get(self, path, params=None, timeout=None):
        self.calls += 1
        lo, hi = params["start"], params["end"]
        data = [{"tvg_id": "t1", "title": "Now", "start_time": lo, "end_time": hi, "description": "about it"},
                {"tvg_id": "t2", "title": "Kid", "start_time": lo, "end_time": hi, "description": ""}]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": data})


class FakeChannels:
    async def get(self):
        return {"channels": [{"id": 1, "uuid": "u1", "tvg_id": "t1"}, {"id": 2, "uuid": "u2", "tvg_id": "t2"}], "groups": []}


class Lookup(unittest.TestCase):
    def setUp(self):
        from zapp import db
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.g = Guide(FakeDc(), FakeChannels(), self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_descs(self):
        async def go():
            b = json.loads((await self.g.body(12)).raw)
            at = b["channels"]["1"][0]["start"]
            self.assertNotIn("description", b["channels"]["1"][0])
            self.assertEqual(await self.g.descs("1", at), {at: "about it"})
            self.assertEqual(await self.g.descs("2", at), {})  # empty ones not sent
            self.assertEqual(await self.g.descs("1", "2000-01-01T00:00:00Z"), {})  # not in memory: nothing, no fetch
            self.assertEqual(await self.g.descs("1", at, frozenset({"2"})), {})  # kid: not its channel
            self.assertEqual(self.g.dc.calls, 1)
            # offsets: keys are the shifted (shown) times
            self.g.offsets = {"x": 1}
            self.g.chan_off = lambda: asyncio.sleep(0, {"1": 30})
            self.g.over += 1
            v = await self.g.view(self.g.data)
            at2 = v["1"][0]["start"]
            self.assertNotEqual(at2, at)
            self.assertEqual(await self.g.descs("1", at2), {at2: "about it"})
        asyncio.run(go())

    def test_memo_lru_and_view_drop(self):
        async def go():
            await self.g.body(12)
            self.assertIsInstance(self.g.memo, G.Lru)
            for h in range(1, 27):
                await self.g.body(h)
            self.assertEqual(len(self.g.memo), G.MEMO)  # bounded, newest kept (no wholesale reset)
            self.assertIn(26, [k[0] for k in self.g.memo])
            b1 = await self.g.body(12)
            self.assertIs(await self.g.body(12), b1)  # same step: same body object
            old = self.g.data
            self.g.views.put(id(old), (old, {}, old))
            await self.g._refresh()
            self.assertNotIn(id(old), self.g.views)
            self.assertEqual(len(self.g.memo), 0)
        asyncio.run(go())


class FakeGuide:
    def __init__(self):
        self.asked = []

    async def descs(self, cid, at, only=None):
        self.asked.append((cid, at, only))
        return {at: "plot"} if cid == "1" else {}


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
        return {"channels": [{"id": 1, "group_id": 5}, {"id": 2, "group_id": 6}], "groups": [{"id": 5}, {"id": 6}]}

    def tearDown(self):
        for k in self.KEYS:
            if hasattr(self.main._inner.state, k):
                delattr(self.main._inner.state, k)
        self.main._kid_only.clear()
        self.conn.close()
        self.tmp.cleanup()

    def test_desc_route(self):
        r = self.c.get("/api/guide/desc", params={"ch": "1", "at": "2026-11-28T10:00:00Z"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"d": {"2026-11-28T10:00:00Z": "plot"}})
        self.assertIn("max-age", r.headers["cache-control"])
        for bad in ({"ch": "x", "at": "2026-11-28T10:00:00Z"}, {"ch": "1"}, {"ch": "1", "at": "z" * 50}):
            self.assertEqual(self.c.get("/api/guide/desc", params=bad).status_code, 400, bad)
        self.assertEqual(len(self.fg.asked), 1)

    def test_desc_kid(self):
        from zapp import kids
        k = self.main._inner.state.kids = self.main._inner.state.hidden.kids = kids.Kids(self.conn)
        k._put(1, {"groups": [6]})
        self.c.get("/api/guide/desc", params={"ch": "1", "at": "2026-11-28T10:00:00Z"})
        self.assertEqual(self.fg.asked[-1][2], frozenset({"2"}))

    def test_record_fill(self):
        from zapp import dvr
        st = SimpleNamespace(guide=self.fg)
        p = dvr.clean_program({"title": "A", "start_time": "2026-11-28T10:00:00.000Z", "end_time": "2026-11-28T11:00:00.000Z"})
        out = asyncio.run(self.main._fill_desc(st, 1, p))
        self.assertEqual(out["description"], "plot")
        self.assertEqual(self.fg.asked[-1][:2], ("1", "2026-11-28T10:00:00Z"))
        self.assertNotIn("description", asyncio.run(self.main._fill_desc(st, 2, p)))  # none known: as sent
        self.assertIs(asyncio.run(self.main._fill_desc(SimpleNamespace(), 1, p)), p)  # no guide: unchanged
