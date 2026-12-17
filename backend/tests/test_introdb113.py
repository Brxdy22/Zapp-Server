"""1.1.3: IntroDB marks (skipdb.py). Dump verify / parse / import (good, bad sha, bad size, bad header, partial,
rollback keeps the old data), refresh over a mock transport (unchanged dump = no download, offline = quiet
fallback, request whitelist), sanity filter vs file duration, merge order (chapters > IntroDB), TMDB -> IMDb id
cache (TTL, miss, error retry, never waits), GET .../marks shape (pending = no-store), learned length prefs +
skipJump. No network."""
import asyncio
import gzip
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from starlette.requests import Request

from zapp import main, profiles, skipdb, skipmarks
from zapp.skipdb import DumpError, SkipDb, merge, sane

HEAD = ",".join(skipdb.SEG_HEAD)
NHEAD = ",".join(skipdb.NONE_HEAD)


def gz(lines):
    return gzip.compress(("\n".join(lines) + "\n").encode())


SEG = gz([HEAD,
          "tt0000001,f,1,1,intro,60000,90000,1.000,3,2026-01-01T00:00:00Z",
          "tt0000001,f,1,1,recap,0,20000,1.000,1,2026-01-01T00:00:00Z",
          "tt0000001,f,1,1,outro,2500000,2560000,1.000,2,2026-01-01T00:00:00Z",
          "tt0000001,f,1,1,post-credits,2560000,2600000,0.900,1,2026-01-01T00:00:00Z",
          "tt0000001,f,1,2,intro,30000,80000,0.200,1,2026-01-01T00:00:00Z",  # low confidence: dropped
          "tt0000002,t,0,0,outro,5000000,5100000,1.000,1,2026-01-01T00:00:00Z",  # movie: not kept
          "bad,f,1,1,intro,1,2,1.000,1,x",
          "tt0000003,f,1,1,intro,90000,60000,1.000,1,x",  # end before start
          "tt0000003,f,1,1,opening,1000,9000,1.000,1,x"])  # unknown segment
NONE = gz([NHEAD, "tt0000001,f,1,3,intro,2026-01-01T00:00:00Z", "tt0000002,t,0,0,intro,x"])


def man(seg=SEG, none=NONE, rows=8, **over):
    f = [{"name": "segments.csv.gz", "rows": rows, "bytes": len(seg), "sha256": hashlib.sha256(seg).hexdigest()},
         {"name": "segmentless.csv.gz", "rows": 2, "bytes": len(none), "sha256": hashlib.sha256(none).hexdigest()}]
    f[0].update(over)
    return {"schema_version": 1, "generated_at": "2026-12-16T06:13:50Z", "files": f}


class Parse(unittest.TestCase):
    def test_segments(self):
        rows, seen = skipdb.parse_segments(SEG)
        self.assertEqual(seen, 9)
        self.assertEqual(sorted(r[3] for r in rows), ["credits", "intro", "postcredits", "recap"])
        self.assertTrue(all(r[0] == "tt0000001" for r in rows))
        self.assertIn(("tt0000001", 1, 1, "intro", 60000, 90000, 1.0, 3), rows)
        self.assertEqual(skipdb.parse_absent(NONE), [("tt0000001", 1, 3, "intro")])

    def test_header_and_gzip(self):
        with self.assertRaises(DumpError):
            skipdb.parse_segments(gz(["imdb,season,episode", "tt0000001,1,1"]))
        with self.assertRaises(DumpError):
            skipdb.parse_segments(b"not gzip")
        with self.assertRaises(DumpError):
            skipdb.parse_segments(SEG[: len(SEG) // 2])  # cut download

    def test_verify(self):
        e = man()["files"][0]
        skipdb.verify(SEG, e)
        with self.assertRaises(DumpError):
            skipdb.verify(SEG + b"x", e)  # size
        with self.assertRaises(DumpError):
            skipdb.verify(SEG, {**e, "sha256": "0" * 64})
        with self.assertRaises(DumpError):
            skipdb.verify(SEG, {"name": "x"})


class Sane(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(sane("intro", 60, 90, 2700), (60, 90))
        self.assertIsNone(sane("intro", 90, 60, 2700))  # start >= end
        self.assertIsNone(sane("intro", 60, 62, 2700))  # < 5 s
        self.assertIsNone(sane("intro", 0, 200, 2700))  # > 180 s
        self.assertIsNone(sane("intro", 1500, 1530, 2700))  # second half
        self.assertIsNone(sane("credits", 600, 660, 2700))  # first half
        self.assertEqual(sane("credits", 2650, 2703, 2700), (2650, 2700))  # clamped to the file
        self.assertIsNone(sane("credits", 2650, 2760, 2700))  # well past the end: another cut
        self.assertIsNone(sane("credits", 2700, 2760, 2700))  # starts at the end
        self.assertEqual(sane("intro", 1000, 1060, 0), (1000, 1060))  # no duration: length rules only
        self.assertIsNone(sane("intro", 2000, 2060, 0))
        self.assertIsNone(sane("bogus", 0, 10, 0))

    def test_merge(self):
        ch = [{"type": "intro", "start": 50.0, "end": 80.0}]
        db = [{"type": "intro", "start": 60.0, "end": 90.0, "src": "introdb"},
              {"type": "credits", "start": 2500.0, "end": 2560.0, "src": "introdb"}]
        m = merge(ch, db)
        self.assertEqual([(x["type"], x["src"], x["start"]) for x in m],
                         [("intro", "chapter", 50.0), ("credits", "introdb", 2500.0)])
        self.assertEqual(merge([], db), db)


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reqs = []
        self.files = {"manifest.json": json.dumps(man()).encode(), "segments.csv.gz": SEG,
                      "segmentless.csv.gz": NONE}
        self.down = False

        def handle(req):
            self.reqs.append(req)
            if self.down:
                raise httpx.ConnectError("down")
            name = req.url.path.rsplit("/", 1)[-1]
            body = self.files.get(name)
            return httpx.Response(200 if body is not None else 404, content=body or b"")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.sk = SkipDb(Path(self.tmp.name), None, client)

    async def asyncTearDown(self):
        await self.sk.close()
        self.tmp.cleanup()


class Import(Base):
    async def test_refresh_import_and_unchanged(self):
        self.assertTrue(await self.sk.refresh())
        st = self.sk.status()
        self.assertEqual((st["rows"], st["date"], st["err"]), (4, "2026-12-16T06:13:50Z", None))
        self.assertIsNotNone(st["ok"])
        rows, none = self.sk.lookup("tt0000001", 1, 1)
        self.assertEqual(len(rows), 4)
        self.assertEqual(self.sk.lookup("tt0000001", 1, 3), ([], ["intro"]))
        # requests: only the three dump files, no query string, generic UA
        self.assertEqual([r.url.path for r in self.reqs], ["/latest/manifest.json", "/latest/segments.csv.gz",
                                                          "/latest/segmentless.csv.gz"])
        self.assertTrue(all(r.url.host == "data.introdb.app" and not r.url.query for r in self.reqs))
        self.assertTrue(all(r.headers["user-agent"] == "Zapp" for r in self.reqs))
        # same sha next day: manifest only
        self.reqs.clear()
        self.assertTrue(await self.sk.refresh())
        self.assertEqual([r.url.path for r in self.reqs], ["/latest/manifest.json"])
        # status survives a restart (own file)
        self.assertEqual(SkipDb(Path(self.tmp.name)).status()["rows"], 4)

    async def test_bad_sha_keeps_old(self):
        self.assertTrue(await self.sk.refresh())
        new = gz([HEAD, "tt0000009,f,1,1,intro,1000,40000,1.000,1,x"])
        self.files["segments.csv.gz"] = new
        m = man(seg=new, rows=1)
        m["files"][0]["sha256"] = "f" * 64
        self.files["manifest.json"] = json.dumps(m).encode()
        self.assertFalse(await self.sk.refresh())
        self.assertEqual(self.sk.status()["err"], "sha256")
        self.assertEqual(self.sk.status()["rows"], 4)
        self.assertEqual(len(self.sk.lookup("tt0000001", 1, 1)[0]), 4)
        self.assertEqual(self.sk.lookup("tt0000009", 1, 1), ([], []))

    async def test_partial_and_header(self):
        self.files["manifest.json"] = json.dumps(man(rows=1000)).encode()
        self.assertFalse(await self.sk.refresh())
        self.assertEqual(self.sk.status()["err"], "partial file")
        bad = gz(["a,b,c", "1,2,3"])
        self.files["segments.csv.gz"] = bad
        self.files["manifest.json"] = json.dumps(man(seg=bad, rows=1)).encode()
        self.assertFalse(await self.sk.refresh())
        self.assertEqual(self.sk.status()["err"], "header")
        self.assertEqual(self.sk.status()["rows"], 0)

    async def test_offline_quiet(self):
        self.down = True
        self.assertFalse(await self.sk.refresh())
        self.assertEqual(self.sk.status()["err"], "ConnectError")
        self.assertEqual(self.sk.marks(None, 1, 1), {"marks": [], "none": [], "pending": False})

    async def test_rollback_mid_swap(self):
        self.assertTrue(await self.sk.refresh())
        orig = self.sk.conn

        class Boom:
            def __init__(self, c):
                self.c = c

            def executemany(self, sql, rows):
                if sql.startswith("INSERT OR REPLACE INTO absent"):
                    raise RuntimeError("disk")
                return self.c.executemany(sql, rows)

            def __getattr__(self, k):
                return getattr(self.c, k)

        self.sk.conn = Boom(orig)
        new = gz([HEAD, "tt0000009,f,1,1,intro,1000,40000,1.000,1,x"])
        with self.assertRaises(RuntimeError):
            self.sk.import_blobs({"segments.csv.gz": new, "segmentless.csv.gz": NONE}, 1, "d", ["a", "b"])
        self.sk.conn = orig
        self.assertEqual(len(self.sk.lookup("tt0000001", 1, 1)[0]), 4)  # old data still there
        self.assertEqual(self.sk.lookup("tt0000009", 1, 1), ([], []))
        self.assertEqual(self.sk.status()["rows"], 4)


class FakeTmdb:
    def __init__(self, answers):
        self.on = True
        self.calls = []
        self.answers = answers

        def handle(req):
            self.calls.append(req.url.path)
            tid = int(req.url.path.split("/")[3])
            a = self.answers.get(tid)
            if isinstance(a, Exception):
                raise a
            code, body = a if a else (404, {})
            return httpx.Response(code, json=body)

        self.api = httpx.AsyncClient(base_url="https://api.themoviedb.org/3", transport=httpx.MockTransport(handle))

    def backoff(self, wait):
        pass


class Ids(Base):
    async def test_map_ttl_negative_error(self):
        await self.sk.refresh()
        tm = self.sk.tmdb = FakeTmdb({10: (200, {"imdb_id": "tt0000001", "tvdb_id": 5}), 11: (200, {"imdb_id": None}),
                                      12: (500, {}), 13: httpx.ConnectError("x")})
        # first ask: pending, never waits
        self.assertEqual(self.sk.marks(10, 1, 1, 2700), {"marks": [], "none": [], "pending": True})
        await asyncio.gather(*list(self.sk.inflight.values()))
        m = self.sk.marks(10, 1, 1, 2700)
        self.assertFalse(m["pending"])
        self.assertEqual([(x["type"], x["start"], x["end"], x["src"]) for x in m["marks"]],
                         [("recap", 0.0, 20.0, "introdb"), ("intro", 60.0, 90.0, "introdb"),
                          ("credits", 2500.0, 2560.0, "introdb"), ("postcredits", 2560.0, 2600.0, "introdb")])
        self.assertEqual(self.sk.marks(10, 1, 3, 2700)["none"], ["intro"])
        self.assertEqual(tm.calls, ["/3/tv/10/external_ids"])
        self.sk.marks(10, 1, 1, 2700)
        self.assertEqual(len(tm.calls), 1)  # cached
        # sanity vs a shorter cut: credits past the end are dropped
        self.assertEqual([x["type"] for x in self.sk.marks(10, 1, 1, 1800)["marks"]], ["recap", "intro"])
        # miss: cached a day, not asked again
        self.sk.marks(11, 1, 1)
        await asyncio.gather(*list(self.sk.inflight.values()))
        self.assertEqual(self.sk.ext_cached(11), (None, True))
        self.sk.marks(11, 1, 1)
        self.assertEqual(tm.calls.count("/3/tv/11/external_ids"), 1)
        # TTLs
        with self.sk.lock:
            self.sk.conn.execute("UPDATE ext_ids SET fetched = ? WHERE tmdb = 11", (time.time() - skipdb.EXT_MISS - 1,))
            self.sk.conn.execute("UPDATE ext_ids SET fetched = ? WHERE tmdb = 10", (time.time() - 2 * 86400,))
            self.sk.conn.commit()
        self.assertEqual(self.sk.ext_cached(11), (None, False))
        self.assertEqual(self.sk.ext_cached(10), ("tt0000001", True))  # 2 d < 30 d
        # errors: not cached, retried only after EXT_ERR
        for tid in (12, 13):
            self.assertTrue(self.sk.marks(tid, 1, 1)["pending"])
            await asyncio.gather(*list(self.sk.inflight.values()))
            self.assertEqual(self.sk.ext_cached(tid), (None, False))
            self.assertEqual(self.sk.marks(tid, 1, 1)["pending"], False)  # backing off
        self.assertEqual(tm.calls.count("/3/tv/12/external_ids"), 1)
        await tm.api.aclose()

    async def test_no_key_no_request(self):
        tm = self.sk.tmdb = FakeTmdb({})
        tm.on = False
        self.assertEqual(self.sk.marks(10, 1, 1), {"marks": [], "none": [], "pending": False})
        self.assertEqual(tm.calls, [])
        await tm.api.aclose()


class Endpoint(Base):
    def _req(self, eid, state, inm=None):
        hd = [(b"if-none-match", inm.encode())] if inm else []
        return Request({"type": "http", "method": "GET", "path": "/x", "query_string": b"", "headers": hd,
                        "path_params": {"eid": eid}, "app": SimpleNamespace(state=state), "state": {"profile": 1}})

    async def test_marks_shape(self):
        await self.sk.refresh()
        tm = self.sk.tmdb = FakeTmdb({10: (200, {"imdb_id": "tt0000001"})})
        cached = {"e7": {"duration": 2700.0, "marks": [{"type": "intro", "start": 50.0, "end": 80.0}]}}
        shows = SimpleNamespace(eps={7: {"sid": 3, "s": 1, "n": 1, "dur": 2700}, 8: {"sid": 4, "s": 1, "n": 1}},
                                infos={3: (time.time(), {"tmdb_id": 10})})
        db = SimpleNamespace(execute=lambda sql, p: SimpleNamespace(fetchone=lambda: None))
        st = SimpleNamespace(vod=SimpleNamespace(_cached_info=lambda mid: cached.get(mid)), shows=shows,
                             skipdb=self.sk, db=db)
        r = await main.vod_marks(self._req(7, st))
        self.assertEqual(r.headers["cache-control"], "no-store")  # pending: the player asks once more
        d = json.loads(r.body)
        self.assertEqual(d, {"marks": [{"type": "intro", "start": 50.0, "end": 80.0, "src": "chapter"}], "none": [],
                             "pending": True})
        await asyncio.gather(*list(self.sk.inflight.values()))
        r = await main.vod_marks(self._req(7, st))
        d = json.loads(r.body)
        self.assertFalse(d["pending"])
        self.assertEqual([(m["type"], m["src"]) for m in d["marks"]],
                         [("recap", "introdb"), ("intro", "chapter"), ("credits", "introdb"),
                          ("postcredits", "introdb")])
        tag = r.headers["etag"]
        self.assertEqual((await main.vod_marks(self._req(7, st, tag))).status_code, 304)
        # series without a tmdb id / unknown episode: chapters only, no request
        self.assertEqual(json.loads((await main.vod_marks(self._req(8, st))).body),
                         {"marks": [], "none": [], "pending": False})
        self.assertEqual(json.loads((await main.vod_marks(self._req(99, st))).body), {"marks": []})
        # a broken lookup never fails the marks
        st.skipdb = SimpleNamespace(marks=lambda *a: 1 / 0)
        self.assertEqual(json.loads((await main.vod_marks(self._req(7, st))).body)["marks"][0]["type"], "intro")
        await tm.api.aclose()

    def test_wired(self):
        src = Path(main.__file__).read_text()
        self.assertIn("app.state.skipdb = skipdb.SkipDb(cfg.data_dir, app.state.tmdb)", src)
        self.assertIn("app.state.skipdb.start()", src)
        self.assertIn("await app.state.skipdb.close()", src)
        st = Path(skipdb.__file__).with_name("stats.py").read_text()
        self.assertIn('"introdb": self._introdb()', st)
        sk = Path(skipdb.__file__).read_text()
        self.assertIn("Contains data from IntroDB (introdb.app), available under the ODbL.", sk)
        self.assertNotIn("api.introdb.app", sk)  # dump only: no per-title requests


class Prefs(unittest.TestCase):
    def test_learn_length_and_jump(self):
        self.assertEqual(skipmarks.learn_len(85), 85)
        self.assertEqual(skipmarks.learn_len([30, 115]), 85)  # old absolute pair migrated
        self.assertIsNone(skipmarks.learn_len(3))
        self.assertIsNone(skipmarks.learn_len(301))
        self.assertIsNone(skipmarks.learn_len([0, 901]))
        self.assertIsNone(skipmarks.learn_len(True))
        self.assertEqual(skipmarks.clean_learn({"5:1": 70, "6:1": [10, 60], "7:1": 2}), {"5:1": 70, "6:1": 50})
        for v in (30, 45, 60, 75, 90):
            self.assertEqual(profiles.clean_prefs({"skipJump": v}), {"skipJump": v})
        for v in (85, "60", 60.0, True, None):
            self.assertIsNone(profiles.clean_prefs({"skipJump": v}))
        # no profile (kids included) gets auto-skip unless it turns it on
        self.assertNotIn("skipAuto", profiles.clean_prefs({"skipJump": 60}))


if __name__ == "__main__":
    unittest.main()
