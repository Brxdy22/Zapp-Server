"""0.6-dev95 DVR stage S1 (dvr.py): read-only recordings proxy. Normalize every status (+ an unknown one), kid_ok
default, kid profile filter on the list + 403 on the status route, one 10 s cache + invalidate(), cached list fast
with 200 rows, no paths / URLs / tokens in the output. Fixtures follow the Dispatcharr Recording shape. No network."""
import asyncio
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import dvr, main

import test_kids as tk

NOW = 1_800_000_000
SECRET = "tok3n-not-for-browsers"  # test-only


def iso(t):
    import datetime as dt
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


def rec(i, status="completed", start=NOW - 7200, end=NOW - 3600, kid=None, **cp):
    props = {"status": status, "program": {"id": 9, "title": f"Show {i}", "sub_title": "Pilot", "season": 2,
                                           "episode": 5, "start_time": iso(start), "end_time": iso(end)},
             "file_path": "/data/recordings/TV/Show/S02E05.mkv", "_hls_dir": "/data/recordings/.dvr_1_hls",
             "file_name": "S02E05.mkv", "file_url": f"/api/channels/recordings/{i}/file/?token={SECRET}",
             "output_file_url": f"http://dispatcharr:9191/x?token={SECRET}", "poster_url": f"http://img.example/p.jpg?k={SECRET}",
             "poster_logo_id": 77, "file_size": 1234567, "comskip": {"status": "done"}, **cp}
    if status is None:
        props.pop("status")
    if kid is not None:
        props["zapp"] = {"pid": 1, "kid_ok": kid}
    return {"id": i, "channel": 3, "start_time": iso(start), "end_time": iso(end), "task_id": SECRET,
            "custom_properties": props}


class FakeDc:
    def __init__(self, rows):
        self.rows = rows
        self.calls = 0
        self.fail = False

    async def get_json(self, path, **kw):
        assert path == dvr.PATH
        self.calls += 1
        if self.fail:
            raise RuntimeError("down")
        return self.rows


class Normalize(unittest.TestCase):
    KEYS = {"id", "ch", "title", "sub", "start", "end", "status", "poster", "progress", "size", "series", "kid_ok",
            "play", "rule"}  # dev99: playable flag; dev103: series rule row

    def test_all_statuses_and_unknown(self):
        for s in dvr.STATUSES + ("cancelled", "Weird-New"):
            r = dvr.normalize(rec(1, s), NOW)
            self.assertEqual(set(r), self.KEYS)
            self.assertEqual(r["status"], s.lower())
        r = dvr.normalize(rec(1, "completed"), NOW)
        self.assertEqual((r["id"], r["ch"], r["title"], r["sub"], r["series"], r["size"], r["progress"]),
                         (1, 3, "Show 1", "Pilot", "S2E5", 1234567, 1.0))
        self.assertEqual((r["start"], r["end"]), (NOW - 7200, NOW - 3600))
        self.assertEqual(r["poster"], "/api/logo/77")

    def test_missing_status_and_progress(self):
        self.assertEqual(dvr.normalize(rec(1, None, NOW + 60, NOW + 3660), NOW)["status"], "scheduled")  # series rule row
        self.assertEqual(dvr.normalize(rec(1, None), NOW)["status"], "unknown")
        r = dvr.normalize(rec(1, "recording", NOW - 900, NOW + 2700, file_size=None, bytes_written=5000), NOW)
        self.assertEqual((r["progress"], r["size"]), (0.25, 5000))
        self.assertEqual(dvr.normalize(rec(1, "scheduled", NOW + 60, NOW + 600), NOW)["progress"], 0.0)

    def test_kid_ok_default_false(self):
        self.assertIs(dvr.normalize(rec(1), NOW)["kid_ok"], False)
        self.assertIs(dvr.normalize(rec(1, kid=False), NOW)["kid_ok"], False)
        self.assertIs(dvr.normalize(rec(1, kid="yes"), NOW)["kid_ok"], False)  # only a real true
        self.assertIs(dvr.normalize(rec(1, kid=True), NOW)["kid_ok"], True)

    def test_junk_and_fallbacks(self):
        for bad in (None, "x", {}, {"id": "1"}, {"id": True}):
            self.assertIsNone(dvr.normalize(bad, NOW))
        r = dvr.normalize({"id": 5, "channel": None, "start_time": "junk", "end_time": None,
                           "custom_properties": {"status": "recording", "rule": {"type": "recurring", "name": "Nightly"},
                                                 "description": "Recurring recording"}}, NOW)
        self.assertEqual((r["title"], r["series"], r["poster"], r["size"], r["ch"], r["start"], r["progress"]),
                         ("Recurring recording", "Nightly", None, None, None, None, 0.0))

    def test_no_secrets_in_output(self):
        rows = [dvr.normalize(rec(i, s), NOW) for i, s in enumerate(dvr.STATUSES, 1)]
        out = json.dumps({"items": rows, "counts": dvr.counts(rows)})
        for bad in (SECRET, "token", "/data/recordings", "file_path", "_hls_dir", ".mkv", "http", "dispatcharr",
                    "/api/channels/recordings"):
            self.assertNotIn(bad, out)


class Cache(unittest.TestCase):
    def test_ttl_and_invalidate(self):
        dc = FakeDc([rec(1), rec(2, "scheduled", NOW + 60, NOW + 600)])
        d = dvr.Dvr(dc, Path("/tmp"))
        self.assertEqual(d.ttl, 10.0)

        async def go():
            a = await d.list()
            b = await d.list()
            self.assertIs(a, b)
            self.assertEqual(dc.calls, 1)  # one fetch for every caller inside 10 s
            await asyncio.gather(*(d.list() for _ in range(20)))
            self.assertEqual(dc.calls, 1)
            d.fetched -= 10.1  # 10 s later
            await d.list()
            self.assertEqual(dc.calls, 2)
            d.invalidate()
            await d.list()
            self.assertEqual(dc.calls, 3)
            dc.fail = True  # Dispatcharr down: old list kept, no retry storm
            d.invalidate()
            self.assertEqual(len(await d.list()), 2)
            await d.list()
            self.assertEqual(dc.calls, 4)
            st = await d.status()
            self.assertEqual((st["count"], st["scheduled"], st["recording"]), (2, 1, 0))
            self.assertIsInstance(st["free_gb"], float)
            self.assertIn(st["disk"], ("recordings", "data"))
            self.assertEqual(a[0]["id"], 2)  # newest start first

        asyncio.run(go())

    def test_first_fetch_failure_raises_and_paginated(self):
        dc = FakeDc([])
        dc.fail = True
        d = dvr.Dvr(dc, Path("/tmp"))
        with self.assertRaises(RuntimeError):
            asyncio.run(d.list())
        dc.fail, dc.rows = False, {"count": 1, "results": [rec(4)]}
        d.invalidate()
        self.assertEqual([r["id"] for r in asyncio.run(d.list())], [4])

    def test_disk_path_fallback(self):
        p, src = dvr.disk_path(Path("/tmp"))
        if not Path("/data/recordings").is_dir():
            self.assertEqual((p, src), (Path("/tmp"), "data"))

    def test_perf_cached_200_rows(self):
        rows = [rec(i, dvr.STATUSES[i % 6], kid=i % 3 == 0) for i in range(1, 201)]
        d = dvr.Dvr(FakeDc(rows), Path("/tmp"))

        async def go():
            await d.list()
            t = time.perf_counter()
            for _ in range(10):
                b = await d.body(False)
                await d.body(True)
            return (time.perf_counter() - t) / 10, b

        per, b = asyncio.run(go())
        self.assertEqual(len(b["items"]), 200)
        self.assertLess(per, 0.05)


class Routes(unittest.TestCase):
    KEYS = tk.Routes.KEYS
    add = tk.Routes.add
    setup_kid = tk.Routes.setup_kid

    def setUp(self):
        tk.Routes.setUp(self)
        self.dc = FakeDc([rec(1, kid=True), rec(2), rec(3, "recording", NOW - 60, NOW + 600, kid=False)])
        main._inner.state.dvr = dvr.Dvr(self.dc, Path("/tmp"))

    def tearDown(self):
        if hasattr(main._inner.state, "dvr"):
            delattr(main._inner.state, "dvr")
        tk.Routes.tearDown(self)

    def test_main_sees_all_status_ok(self):
        d = self.c.get("/api/dvr/recordings").json()
        self.assertEqual(sorted(r["id"] for r in d["items"]), [1, 2, 3])
        self.assertEqual((d["counts"]["total"], d["counts"]["completed"], d["counts"]["recording"]), (3, 2, 1))
        s = self.c.get("/api/dvr/status").json()
        self.assertEqual((s["count"], s["recording"], s["scheduled"]), (3, 1, 0))
        self.assertNotIn(SECRET, json.dumps(d) + json.dumps(s))

    def test_kid_filtered_list_and_status_403(self):
        self.setup_kid()
        h = {"X-Zapp-Profile": str(self.kid)}
        d = self.c.get("/api/dvr/recordings", headers=h).json()
        self.assertEqual([r["id"] for r in d["items"]], [1])  # only kid OK rows
        self.assertEqual(d["counts"]["total"], 1)
        r = self.c.get("/api/dvr/status", headers=h)
        self.assertEqual(r.status_code, 403)
        self.assertTrue(main._inner.state.kids.refuse(self.kid, "/api/dvr/status", "GET"))
        self.assertFalse(main._inner.state.kids.refuse(1, "/api/dvr/status", "GET"))
        self.assertEqual(len(self.c.get("/api/dvr/recordings").json()["items"]), 3)  # main still all

    def test_upstream_down_502(self):
        self.dc.fail = True
        self.assertEqual(self.c.get("/api/dvr/recordings").status_code, 502)
        self.assertEqual(self.c.get("/api/dvr/status").status_code, 502)


if __name__ == "__main__":
    unittest.main()
