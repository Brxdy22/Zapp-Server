"""1.2.1-dev1: TV first-frame metric: POST /api/device/metric (device token only, <= 512 B, validated), memory
ring of the last 100 per TV, p50 / p90 per kind + engine in GET /api/devices."""
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, main, tvmetric
from zapp.settings import Settings


class Pure(unittest.TestCase):
    def test_clean(self):
        ok = {"eng": "native", "kind": "live", "ff": 850, "cls": "hi",
              "zap": {"keep": True, "pl": 120, "seg": 300, "vinit": -1, "ready": 700}}
        self.assertEqual(tvmetric.clean(ok), ok)
        self.assertEqual(tvmetric.clean({"eng": "web", "kind": "vod", "ff": 0}),
                         {"eng": "web", "kind": "vod", "ff": 0, "cls": ""})
        bad = [None, [], "x", 5, {}, {"eng": "web", "kind": "vod"},
               {"eng": "exo", "kind": "vod", "ff": 1}, {"eng": "web", "kind": "radio", "ff": 1},
               {"eng": "web", "kind": "vod", "ff": -1}, {"eng": "web", "kind": "vod", "ff": 1.5},
               {"eng": "web", "kind": "vod", "ff": True}, {"eng": "web", "kind": "vod", "ff": tvmetric.FF_MAX + 1},
               {"eng": "web", "kind": "vod", "ff": "9"}, {"eng": "web", "kind": "vod", "ff": 1, "cls": "mid"},
               {"eng": "web", "kind": "vod", "ff": 1, "x": 1}, {"eng": "web", "kind": "vod", "ff": 1, "zap": []},
               {"eng": "web", "kind": "vod", "ff": 1, "zap": {"keep": 1}},
               {"eng": "web", "kind": "vod", "ff": 1, "zap": {"pl": -2}},
               {"eng": "web", "kind": "vod", "ff": 1, "zap": {"other": 1}}]
        for b in bad:
            self.assertIsNone(tvmetric.clean(b), b)

    def test_pct(self):
        self.assertIsNone(tvmetric.pct([], 50))
        self.assertEqual(tvmetric.pct([7], 90), 7)
        v = list(range(1, 11))
        self.assertEqual((tvmetric.pct(v, 50), tvmetric.pct(v, 90)), (5, 9))
        self.assertEqual(tvmetric.pct(list(range(1, 101)), 90), 90)

    def test_ring_gap_summary(self):
        m = tvmetric.Metrics()
        self.assertEqual(m.summary(1), [])
        self.assertTrue(m.add(1, {"eng": "web", "kind": "vod", "ff": 100, "cls": ""}, 10.0))
        self.assertFalse(m.add(1, {"eng": "web", "kind": "vod", "ff": 1, "cls": ""}, 10.5))  # 1 s gap
        for k in range(150):
            m.add(1, {"eng": "native", "kind": "live", "ff": 1000 + k, "cls": "hi"}, 20.0 + k * 2)
        s = m.summary(1)
        self.assertEqual(len(m.rings[1]), tvmetric.RING)
        self.assertEqual(s, [{"kind": "live", "eng": "native", "n": 100, "p50": 1099, "p90": 1139}])  # oldest gone
        m.drop(1)
        self.assertEqual(m.summary(1), [])


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = Settings(self.conn)
        st.auth = auth.Auth(self.conn, required=False)
        st.devices = self.d = devices.Devices(self.conn)
        self.web = TestClient(main.app)
        self.tv = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices"):
            delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def pair(self, name="Living room"):
        s = self.tv.post("/api/device/pair/start").json()
        dev = self.web.post("/api/device/pair/approve", json={"code": s["code"], "name": name}).json()["device"]
        tok = self.tv.get("/api/device/pair/poll", params={"poll_id": s["poll_id"]}).json()["token"]
        return {"Authorization": f"Bearer {tok}"}, dev

    def test_route_not_denied(self):
        self.assertFalse(devices.denied("/api/device/metric", "POST"))
        self.assertTrue(devices.denied("/api/devices", "GET"))

    def test_post_and_list(self):
        h, dev = self.pair()
        r = self.tv.post("/api/device/metric", headers=h, json={"eng": "native", "kind": "live", "ff": 900, "cls": "hi",
                                                                "zap": {"keep": False, "pl": 100, "seg": 300}})
        self.assertEqual(r.status_code, 204, r.text)
        self.d.metric.last.clear()  # skip the 1 s gap
        self.assertEqual(self.tv.post("/api/device/metric", headers=h,
                                      json={"eng": "web", "kind": "vod", "ff": 2500}).status_code, 204)
        lst = self.web.get("/api/devices").json()["devices"]
        self.assertEqual(lst[0]["ff"], [{"kind": "live", "eng": "native", "n": 1, "p50": 900, "p90": 900},
                                        {"kind": "vod", "eng": "web", "n": 1, "p50": 2500, "p90": 2500}])
        self.assertEqual(self.web.delete(f"/api/devices/{dev['id']}").status_code, 204)
        self.assertNotIn(dev["id"], self.d.metric.rings)

    def test_rejects(self):
        h, _ = self.pair()
        good = {"eng": "web", "kind": "vod", "ff": 10}
        self.assertEqual(self.web.post("/api/device/metric", json=good).status_code, 401)  # web login: no device
        self.assertEqual(self.tv.post("/api/device/metric", json=good).status_code, 401)
        self.assertEqual(self.tv.post("/api/device/metric", headers={"Authorization": "Bearer nope"},
                                      json=good).status_code, 401)
        self.assertIn(self.tv.get("/api/device/metric", headers=h).status_code, (404, 405))  # POST only
        for b in ({"eng": "web"}, {**good, "ff": -5}, {**good, "pad": "x" * 600}):
            self.assertEqual(self.tv.post("/api/device/metric", headers=h, json=b).status_code, 400, b)
        self.assertEqual(self.tv.post("/api/device/metric", headers={**h, "content-type": "application/json"},
                                      content=b"{bad").status_code, 400)
        self.assertEqual(self.tv.post("/api/device/metric", headers={**h, "content-type": "text/plain"},
                                      content=b'{"eng":"web","kind":"vod","ff":1}').status_code, 400)
        self.assertEqual(self.d.metric.rings, {})


if __name__ == "__main__":
    unittest.main()
