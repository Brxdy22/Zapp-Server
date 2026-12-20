"""1.0-rc1: pre-release aware "TV app older than server" compare, TEAMARR_URL empty = sports feature off
(no Teamarr / ESPN request at all, Live now = event channels by tvg_id without scores, teams list says off)."""
import asyncio
import unittest

from test_sports140 import T0, Clock, FakeHttp, RouteTest, row, run, view

from zapp import TV_APP, __version__, devices, sports


class VersionTest(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(__version__, "1.3.2.3-dev3")
        self.assertEqual(TV_APP, "1.5.1")

    def test_prerelease_order(self):
        o = devices.older
        self.assertTrue(o("0.9.6", "1.0-rc1"))
        self.assertFalse(o("1.0-rc1", "1.0-rc1"))
        self.assertTrue(o("1.0-rc1", "1.0"))  # rc installed, 1.0 shipped: older
        self.assertFalse(o("1.0", "1.0-rc1"))
        self.assertFalse(o("1.0.0", "1.0"))
        self.assertTrue(o("1.0-rc1", "1.0-rc2"))
        self.assertTrue(o("1.0-rc2", "1.0-rc10"))  # numeric, not text order
        self.assertTrue(o("1.0-beta.2", "1.0-rc1"))
        self.assertFalse(o("1.0.1-rc1", "1.0"))
        self.assertFalse(o("junk", "1.0-rc1"))
        self.assertFalse(o(None, "1.0-rc1"))
        self.assertFalse(o("1.0-rc1", "junk"))

    def test_default_ref_is_tv_app(self):
        self.assertTrue(devices.older("0.9.6"))
        self.assertFalse(devices.older(TV_APP))


class OffTest(unittest.TestCase):
    def test_default_url_empty(self):
        self.assertEqual(sports.TEAMARR_URL, "")
        self.assertTrue(sports.Sports().off)
        self.assertTrue(sports.Sports(url="  ").off)
        self.assertFalse(sports.Sports(url="http://teamarr.test/").off)
        self.assertEqual(sports.Sports(url="http://teamarr.test/").url, "http://teamarr.test")

    def test_off_never_calls_upstream(self):
        http = FakeHttp({"channels": [row(1, "e1", t=T0 - 600)]})
        clk = Clock()
        s = sports.Sports(http=http, clock=clk, url="")

        async def go():
            s.kick()
            s.kick(object())
            s.touch()
            self.assertFalse(await s.load_map())
            await asyncio.sleep(0)
            self.assertIsNone(s._map_task)
            self.assertFalse(s.running())
        run(go())
        self.assertEqual(http.calls, [])
        self.assertEqual(s.calls, 0)
        # Live now: event channels by tvg_id, no scores
        ev = s.build(view(1, 2, tvg={1: "teamarr-event-9"}), T0)
        self.assertEqual([e["cid"] for e in ev], [1])
        self.assertIsNone(ev[0]["as"])
        self.assertEqual(s.teams(), [])


class OffRouteTest(unittest.TestCase):
    # RouteTest's app + fixtures without re-running its tests; its Sports object is switched off in place
    tearDown = RouteTest.tearDown
    settle = RouteTest.settle

    def setUp(self):
        RouteTest.setUp(self)
        self.sp.url, self.sp.off = "", True

    def test_off_routes(self):
        self.http.calls.clear()
        r = self.c.get("/api/sports/now")
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertTrue(j["off"])
        self.assertEqual(j["ev"], [])  # no teamarr-event-* channels in the fixture list
        self.assertEqual(self.c.get("/api/sync?sp=1").json().get("sp"), None)
        t = self.c.get("/api/sports/teams").json()
        self.assertEqual(t, {"teams": [], "off": True})
        self.settle()
        self.assertEqual(self.http.calls, [])


if __name__ == "__main__":
    unittest.main()
