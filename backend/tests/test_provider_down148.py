"""dev148: provider 5xx answers are structured (no stack trace) and last-good info is served stale."""
import asyncio
import json
import unittest
from types import SimpleNamespace as NS

from zapp import main as m
from zapp.vod import UpstreamDown


class Boom(Exception):
    def __init__(self, code):
        self.response = NS(status_code=code)


class FakeVod:
    moved = None
    sources = {}

    def __init__(self, exc, cached=None):
        self.exc, self.cached = exc, cached

    async def info(self, *a, **k):
        raise self.exc

    def _cached_info(self, mid):
        return self.cached

    def _sk(self, mid, v=""):
        return mid


def req(vod):
    pb = NS(resume_of=lambda *a: None)
    st = NS(vod=vod, playback=pb)
    return NS(app=NS(state=st), query_params={}, path_params={"mid": 5}, headers={}, cookies={}, scope={})


class T(unittest.TestCase):
    def test_is5xx(self):
        self.assertEqual(m._is5xx(Boom(520)), 520)
        self.assertEqual(m._is5xx(Boom(404)), 0)
        self.assertEqual(m._is5xx(ValueError()), 0)

    def test_down_json(self):
        r = m._down_json(503)
        d = json.loads(r.body)
        self.assertEqual((r.status_code, d["code"], d["reason"], d["status"]), (502, "provider_down", "upstream", 503))
        self.assertNotIn("provider_name", d)

    def test_held_has_code(self):
        d = json.loads(m._held(UpstreamDown(500, 4, 2)).body)
        self.assertEqual(d["code"], "provider_down")
        self.assertEqual(d["retry"], 4)

    def test_stale_info(self):
        v = FakeVod(None, {"tracks": {}, "auto": "direct"})
        self.assertTrue(m._stale_info(v, 5)["stale"])
        self.assertIsNone(m._stale_info(FakeVod(None, {"x": 1}), 5))
        self.assertIsNone(m._stale_info(FakeVod(None, None), 5))

    def _call(self, vod):
        r = req(vod)
        old = m._key
        m._key = lambda request: 5
        try:
            return asyncio.run(m.vod_info(r))
        finally:
            m._key = old

    def test_info_5xx_no_cache(self):
        r = self._call(FakeVod(Boom(500)))
        self.assertEqual(r.status_code, 502)
        self.assertEqual(json.loads(r.body)["code"], "provider_down")

    def test_info_held_serves_stale(self):
        vod = FakeVod(UpstreamDown(500, 4, 2), {"tracks": {}, "auto": "direct"})
        r = self._call(vod)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(json.loads(r.body)["stale"])

    def test_info_5xx_serves_stale(self):
        r = self._call(FakeVod(Boom(503), {"tracks": {}, "auto": "direct"}))
        self.assertEqual(r.status_code, 200)

    def test_info_other_error_unchanged(self):
        r = self._call(FakeVod(ValueError("x")))
        self.assertEqual(json.loads(r.body), {"error": "upstream error"})


if __name__ == "__main__":
    unittest.main()
