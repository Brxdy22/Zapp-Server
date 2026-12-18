"""1.2.0.1: /api/tv/rows Watch Next items carry ov (synopsis, clipped) and bd (only when the card image is not made
from the backdrop); GET /api/live/<cid>/now (TV mini card programme, guide memory only, kid rules). No network."""
import unittest

from zapp import tvrows

import test_tvrows141 as t141
from test_tvrows141 import T0, prog

LONG = "word " * 100


class WatchOv(unittest.TestCase):
    def test_ov_clipped_and_bd(self):
        cards = [
            {"kind": "movie", "id": 1, "name": "A", "backdrop": "/api/vod/image/backdrop/a.jpg", "overview": LONG},
            {"kind": "movie", "id": 2, "name": "B", "poster": "/api/vod/poster/6", "backdrop": "/x/b.jpg",
             "overview": "Short."},
            {"kind": "movie", "id": 3, "name": "C", "poster": "/api/vod/poster/7", "overview": ""},
        ]
        a, b, c = tvrows._watch(cards, None)
        self.assertEqual(a["img"], "/api/vod/image/card/a.jpg")
        self.assertNotIn("bd", a)  # derived by the client (card -> backdrop): never sent twice
        self.assertLessEqual(len(a["ov"]), tvrows.OV_MAX + 1)
        self.assertTrue(a["ov"].endswith("…"))
        self.assertEqual((b["img"], b["ar"], b["bd"], b["ov"]), ("/api/vod/poster/6", 1, "/x/b.jpg", "Short."))
        self.assertNotIn("ov", c)
        self.assertNotIn("bd", c)

    def test_now_list(self):
        progs = {"1": [prog("Old", T0 - 7200, T0 - 1800), prog("A", T0 - 1800, T0 + 1800),
                       prog("B", T0 + 1800, T0 + 3600), prog("C", T0 + 3600, T0 + 5400),
                       prog("D", T0 + 5400, T0 + 7200), prog("E", T0 + 7200, T0 + 9000)]}
        l = tvrows.now_list(progs, 1, T0)
        self.assertEqual([p["t"] for p in l], ["A", "B", "C", "D"])  # NOW_MAX, ended one skipped
        self.assertEqual(l[0], {"t": "A", "s": T0 - 1800, "e": T0 + 1800})
        self.assertEqual(tvrows.now_list(progs, 2, T0), [])
        self.assertEqual(tvrows.now_list(None, 1, T0), [])
        self.assertEqual(tvrows.now_list(progs, 1, T0 + 99999), [])


class LiveNow(t141.RowsV2):
    """Reuses the dev141 fixture (channels, guide memory, clock); runs only the tests below."""

    def test_route(self):
        r = self.c.get("/api/live/1/now")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(r.json()["l"], [{"t": "News A", "s": T0 - 1800, "e": T0 + 1800},
                                         {"t": "News B", "s": T0 + 1800, "e": T0 + 5400}])
        self.assertEqual(self.c.get("/api/live/4/now").json(), {"l": []})  # no guide data
        self.assertEqual(self.c.get("/api/live/999/now").status_code, 404)
        self.progs = None  # guide not loaded yet: empty, never a fetch
        self.assertEqual(self.c.get("/api/live/1/now").json(), {"l": []})

    def test_kid_rules(self):
        self.kid_on()  # kid: group 20 only
        _, h = self.tv(self.kid)
        self.assertEqual(self.c.get("/api/live/1/now", headers=h).status_code, 403)  # News: not a kid group
        r = self.c.get("/api/live/3/now", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["l"][0]["t"], "Toon")


# only this file's tests (the dev141 ones run from their own module)
for _n in [n for n in dir(t141.RowsV2) if n.startswith("test_")]:
    setattr(LiveNow, _n, None)

if __name__ == "__main__":
    unittest.main()
