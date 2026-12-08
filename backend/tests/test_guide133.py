"""dev133: grid programmes are keyed by the linked EPG entry's tvg_id; channels with a blank own tvg_id but an EPG
link (row "epg") must match through /api/epg/epgdata/ (one read, cached, parallel with the grid fetch). Old keys
(channel tvg_id, uuid for dummy programmes, id) keep working. DVR series rule scope uses the same guide id."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db, main
from zapp.guide import Guide, _parse


def P(key, title, s="2026-11-18T03:00:00Z", e="2026-11-18T04:00:00Z"):
    return {"tvg_id": key, "title": title, "start_time": s, "end_time": e}


class Parse(unittest.TestCase):
    def test_epg_link_first_then_old_keys(self):
        d = {"data": [P("epg.a", "A"), P("own.b", "B"), P("u3", "dummy"), P("4", "byid"), P("epg.e", "E"),
                      P("own.e", "wrong"), P(None, "null"), P("", "blank")]}
        chans = [{"id": 1, "uuid": "u1", "tvg_id": "", "epg": 10},  # blank own tvg_id, linked EPG
                 {"id": 2, "uuid": "u2", "tvg_id": "own.b"},  # no link: own tvg_id
                 {"id": 3, "uuid": "u3", "tvg_id": None, "epg": 99},  # dummy source: uuid keyed
                 {"id": 4, "uuid": "u4", "tvg_id": None},
                 {"id": 5, "uuid": "u5", "tvg_id": "own.e", "epg": 11},  # link wins over a differing own id
                 {"id": 6, "uuid": "u6", "tvg_id": None},  # nothing: null / blank keyed programmes never match
                 {"id": 7, "uuid": "u7", "tvg_id": ""}]
        tvg_of = {10: "epg.a", 11: "epg.e", 99: "dummy.x"}
        out = _parse(d, chans, tvg_of)
        self.assertEqual({k: [p["title"] for p in v] for k, v in out.items()},
                         {"1": ["A"], "2": ["B"], "3": ["dummy"], "4": ["byid"], "5": ["E"]})
        old = _parse(d, chans)  # no map (read failed): old keys only, same as before dev133
        self.assertEqual(sorted(old), ["2", "3", "4", "5"])
        self.assertEqual(old["5"][0]["title"], "wrong")

    def test_shared_tvg_fans_out(self):
        out = _parse({"data": [P("x", "X")]}, [{"id": 1, "uuid": "a", "epg": 1}, {"id": 2, "uuid": "b", "epg": 1}], {1: "x"})
        self.assertEqual(sorted(out), ["1", "2"])


class Dc:
    def __init__(self, fail=False):
        self.json_calls = 0
        self.fail = fail

    async def get(self, path, params=None, timeout=None):
        assert path == "/api/epg/grid/"
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"data": [P("epg.a", "A", params["start"], params["end"])]})

    async def get_json(self, path):
        assert path == "/api/epg/epgdata/"
        self.json_calls += 1
        if self.fail:
            raise RuntimeError("down")
        return [{"id": 10, "tvg_id": "epg.a", "epg_source": 5, "name": "A"}, {"id": 11, "tvg_id": None}, "junk"]


class Chans:
    async def get(self):
        return {"channels": [{"id": 1, "uuid": "u1", "tvg_id": "", "epg": 10}], "groups": []}


class GuideFetch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_matches_via_map_read_once(self):
        dc = Dc()
        g = Guide(dc, Chans(), self.conn)

        async def go():
            await g.body(12)
            self.assertEqual(list(g.data), ["1"])
            await g.refresh()  # EPG changed: map read again with the fetch
            await g.body(12)
            self.assertEqual(dc.json_calls, 2)
            self.assertEqual(g.gid({"epg": 10, "tvg_id": ""}), "epg.a")
            self.assertEqual(g.gid({"epg": 12, "tvg_id": " own "}), "own")
            self.assertEqual(g.gid({"tvg_id": None}), "")
        asyncio.run(go())

    def test_map_failure_keeps_guide(self):
        dc = Dc(fail=True)
        g = Guide(dc, Chans(), self.conn)

        async def go():
            b = await g.body(12)
            self.assertEqual(g.data, {})  # no map: no match, but the guide still answers
            self.assertTrue(b.raw)
            self.assertEqual(await g.agid({"epg": 10, "tvg_id": ""}), "")
        asyncio.run(go())


class RuleScope(unittest.TestCase):
    def test_blank_own_tvg_uses_epg_link(self):
        class Ch:
            async def find(self, ch):
                return {"id": ch, "uuid": "u", "tvg_id": "", "epg": 10}

        g = Guide(Dc(), Chans(), None)
        st = SimpleNamespace(channels=Ch(), guide=g)
        r = asyncio.run(main._rule_scope(st, {"ch": 1}))
        self.assertEqual(r[:2], (1, "epg.a"))
        r = asyncio.run(main._rule_scope(SimpleNamespace(channels=Ch()), {"ch": 1}))  # no guide: old rule
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
