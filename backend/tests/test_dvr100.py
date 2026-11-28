"""0.6-dev100 DVR stage S5: the Recordings page's list read. GET /api/dvr/recordings carries free_gb (main
profiles only: a kid profile gets kid OK rows and no disk facts) and a content ETag (a re-read of the 10 s server
list is a 304, no body). 50 rows answer well under the 300 ms page budget. Delete of a finished row is a Dispatcharr
DELETE of that row (which removes its file) through the fake upstream only."""
import time
import unittest

import httpx

from zapp import dvr, main

import test_dvr99 as t99
import test_kids as tk

NOW = t99.NOW


class Upstream(t99.Upstream):
    def __call__(self, req: httpx.Request):
        p = req.url.path
        if req.method == "DELETE" and p.startswith(dvr.PATH):
            self.seen.append((f"DELETE {p}", req.headers.get("authorization"), None))
            self.rows.pop(int(p[len(dvr.PATH):].split("/")[0]), None)
            return httpx.Response(204)
        return super().__call__(req)


class Routes(unittest.TestCase):
    KEYS, add, setup_kid = tk.Routes.KEYS, tk.Routes.add, tk.Routes.setup_kid

    def setUp(self):
        tk.Routes.setUp(self)
        self.up = up = Upstream()
        up.rows = {6: t99.row(6, "completed", NOW - 4000, NOW - 2000, kid=True, size=900, remux=True),
                   7: t99.row(7, None, NOW + 600, NOW + 1800)}
        for i in range(48):
            rid = 100 + i
            up.rows[rid] = t99.row(rid, ["completed", "stopped", "recording", None][i % 4], NOW - 86400 + i * 600,
                                   NOW - 86400 + i * 600 + 1800 + (10**6 if i % 4 == 2 else 0), size=10**7, remux=True)
        self.dc = t99.client(up)
        main._inner.state.dvr = dvr.Dvr(self.dc, "/nonexistent", ttl=10)

    def tearDown(self):
        for x in ("dvr",):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tk.Routes.tearDown(self)

    def test_list_free_etag_304(self):
        r = self.c.get("/api/dvr/recordings")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(len(d["items"]), 50)
        self.assertIn("free_gb", d)  # main profile: disk free for the header line
        self.assertEqual(d["counts"]["total"], 50)
        tag = r.headers["etag"]
        self.assertIn("no-cache", r.headers["cache-control"])
        r2 = self.c.get("/api/dvr/recordings", headers={"If-None-Match": tag})
        self.assertEqual((r2.status_code, r2.content), (304, b""))
        self.assertEqual(r2.headers["etag"], tag)
        r3 = self.c.get("/api/dvr/recordings", headers={"If-None-Match": '"other"'})
        self.assertEqual(r3.status_code, 200)

    def test_50_rows_fast(self):
        main._inner.state.dvr.ttl = 0  # every read goes upstream (worst case: normalize 50 rows each time)
        self.c.get("/api/dvr/recordings")
        t = time.perf_counter()
        for _ in range(5):
            self.assertEqual(self.c.get("/api/dvr/recordings").status_code, 200)
        ms = (time.perf_counter() - t) * 1000 / 5
        self.assertLess(ms, 100, f"{ms:.1f} ms per read")  # page budget 300 ms; the server's part is a fraction

    def test_kid_gets_kid_ok_only_no_disk(self):
        self.setup_kid()
        d = self.c.get("/api/dvr/recordings", headers={"X-Zapp-Profile": str(self.kid)}).json()
        self.assertEqual([x["id"] for x in d["items"]], [6])
        self.assertNotIn("free_gb", d)
        h = {"X-Zapp-Profile": str(self.kid)}
        self.assertEqual(self.c.delete("/api/dvr/6", headers=h).status_code, 403)  # kids never delete
        self.assertEqual(self.c.patch("/api/dvr/6/kid", json={"kid_ok": False}, headers=h).status_code, 403)

    def test_delete_finished_is_upstream_delete(self):
        main._inner.state.dvr.ttl = 0
        r = self.c.delete("/api/dvr/6")
        self.assertEqual(r.status_code, 200, r.text)
        dels = [s for s in self.up.seen if s[0].startswith("DELETE")]
        self.assertEqual([s[0] for s in dels], [f"DELETE {dvr.PATH}6/"])
        self.assertEqual(dels[0][1], f"Bearer {t99.SECRET}")  # Zapp's JWT, server side only
        ids = [x["id"] for x in self.c.get("/api/dvr/recordings").json()["items"]]
        self.assertNotIn(6, ids)


if __name__ == "__main__":
    unittest.main()
