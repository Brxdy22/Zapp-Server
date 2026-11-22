"""Snappiness guards: LRU memos, bump throttle, cold catalog reads off the event loop (per-thread
read connections), next grid page in the background, image cache headers, logo upstream errors.
No network."""
import asyncio
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import catalog, db, logos, main
from zapp.body import Lru
from zapp.catalog import Catalog
from zapp.logos import Logos


class LruTest(unittest.TestCase):
    def test_evicts_oldest_not_all(self):
        c = Lru(3)
        for k in "abc":
            c.put(k, k)
        c.get("a")  # refreshed: b is now the oldest
        c.put("d", "d")
        self.assertEqual(list(c), ["c", "a", "d"])
        self.assertIsNone(c.get("b"))


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, self.conn, None)
        self.m.built_at = 1.0  # ready
        self.conn.executemany("INSERT INTO movies (id, name, sname, fname, year, poster) VALUES (?,?,?,?,?,?)",
                              [(i, f"T{i:03}", f"t{i:03}", f"t{i:03}", 2000, 1000 + i) for i in range(1, 131)])
        self.conn.commit()

    async def asyncTearDown(self):
        await self.m.close()
        self.conn.close()
        self.tmp.cleanup()


class Readers(Base):
    async def test_per_thread_and_committed_only(self):
        r1 = db.reader(self.conn)
        self.assertIs(db.reader(self.conn), r1)
        r2 = await asyncio.to_thread(db.reader, self.conn)
        self.assertIsNot(r1, r2)
        self.assertIsNot(r1, self.conn)
        self.conn.execute("DELETE FROM movies WHERE id = 1")  # not committed yet
        self.assertEqual(r1.execute("SELECT COUNT(*) FROM movies").fetchone()[0], 130)
        self.conn.commit()
        self.assertEqual(r1.execute("SELECT COUNT(*) FROM movies").fetchone()[0], 129)
        with self.assertRaises(Exception):  # read only
            r1.execute("DELETE FROM movies")

    async def test_plain_connection_falls_back(self):
        import sqlite3
        c = sqlite3.connect(":memory:")
        self.assertIs(db.reader(c), c)
        c.close()


class Memo(Base):
    async def test_bump_throttled_forced_clears(self):
        b = self.m.list(sort="name")
        self.m._bump(True)
        b = self.m.list(sort="name")
        self.m._bump()  # within GEN_EVERY of the last bump (a fill batch): memo kept
        self.assertIs(self.m.list(sort="name"), b)
        self.assertGreaterEqual(catalog.GEN_EVERY, 300)
        self.m._bump(True)  # build / fill end: dropped
        self.assertIsNot(self.m.list(sort="name"), b)

    async def test_lru_cap(self):
        with mock.patch.object(self.m.bodies, "cap", 3):
            for p in (1, 2, 3):
                self.m.list(sort="name", page=p)
            self.m.list(sort="name", page=1)
            self.m.list(sort="name", page=4)  # evicts page 2 only
            keys = [k.split("|")[-2] for k in self.m.bodies]
            self.assertEqual(keys, ["3", "1", "4"])

    async def test_body_built_across_a_bump_not_kept(self):
        real = self.m.rd

        def rd():
            self.m._bump(True)  # a bump lands while the query runs
            return real()
        with mock.patch.object(self.m, "rd", rd):
            self.m.list(sort="name")
        self.assertEqual(len(self.m.bodies), 0)

    async def test_cold_list_off_loop_and_shared(self):
        calls, threads = [], set()
        real = Catalog.list

        def slow(*a, **kw):
            calls.append(1)
            threads.add(threading.get_ident())
            time.sleep(0.2)
            return real(self.m, *a, **kw)
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1
        t = asyncio.create_task(ticker())
        with mock.patch.object(self.m, "list", slow):
            a, b = await asyncio.gather(self.m.alist(sort="name"), self.m.alist(sort="name"))
        t.cancel()
        self.assertIs(a, b)
        self.assertEqual(len(calls), 1)  # one build for both askers
        self.assertNotIn(threading.get_ident(), threads)
        self.assertGreater(ticks, 5)  # the loop kept running meanwhile
        self.assertIs(await self.m.alist(sort="name"), a)  # memo hit


class NextPage(Base):
    def _req(self, posters, qs):
        state = SimpleNamespace(catalog=self.m, series=self.m, posters=posters)
        return Request({"type": "http", "method": "GET", "path": "/api/vod/movies", "query_string": qs.encode(),
                        "headers": [], "app": SimpleNamespace(state=state)})

    async def test_next_page_in_background(self):
        got = []
        posters = SimpleNamespace(prefetch=lambda pids: got.append(tuple(pids)))
        r = await main._vod_list(self._req(posters, "sort=name&page=1"), "movie")
        d = json.loads(r.body)
        self.assertEqual((len(d["items"]), d["more"]), (60, True))
        self.assertEqual(len(got), 1)  # page 1 posters only, before the answer
        for _ in range(100):
            await asyncio.sleep(0.01)
            if len(got) == 2:
                break
        self.assertEqual(got[1][0], 1061)  # page 2 posters, in the background
        self.assertEqual(len(self.m.bodies), 2)  # page 2 body memoised


class FakeDc:
    def __init__(self, exc=None, status=200):
        self.exc, self.status, self.calls = exc, status, 0

    async def get(self, path, **kw):
        self.calls += 1
        if self.exc:
            raise self.exc
        return SimpleNamespace(status_code=self.status, content=b"PNGDATA" * 10,
                               headers={"content-type": "image/png"})


class Images(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def mk(self, dc, **kw):
        return Logos(dc, Path(self.tmp.name), **kw)

    async def test_unreachable_is_none_and_backs_off(self):
        dc = FakeDc(exc=httpx.ConnectError("refused"))
        lg = self.mk(dc)
        self.assertIsNone(await lg.get(1))
        self.assertIsNone(await lg.get(2))
        self.assertEqual(dc.calls, 1)  # second miss inside DOWN_RETRY: no upstream call
        self.assertEqual(lg.missing, {})  # not remembered as missing
        lg.down_until = 0
        dc.exc = None
        self.assertIsNotNone(await lg.get(2))

    async def test_missing_expires(self):
        dc = FakeDc(status=404)
        lg = self.mk(dc)
        self.assertIsNone(await lg.get(5))
        self.assertIsNone(await lg.get(5))
        self.assertEqual(dc.calls, 1)
        dc.status = 200
        with mock.patch.object(logos.time, "time", return_value=time.time() + logos.MISSING_TTL + 1):
            self.assertIsNotNone(await lg.get(5))
        self.assertEqual(dc.calls, 2)

    async def test_one_timeout_does_not_block_others(self):
        """dev71: a slow logo (read timeout) waits ERROR_TTL alone; the next logo still goes upstream."""
        dc = FakeDc(exc=httpx.ReadTimeout("slow"))
        lg = self.mk(dc)
        self.assertIsNone(await lg.get(1))
        self.assertEqual(lg.down_until, 0.0)
        dc.exc = None
        self.assertIsNotNone(await lg.get(2))
        self.assertIsNone(await lg.get(1))  # inside ERROR_TTL: no new ask
        self.assertEqual(dc.calls, 2)
        with mock.patch.object(logos.time, "time", return_value=time.time() + logos.ERROR_TTL + 1):
            self.assertIsNotNone(await lg.get(1))

    async def test_new_logo_404_retried_soon(self):
        """dev71: Dispatcharr 404s a remote thumbnail it could not fetch in 5 s; asked again after 60 s,
        then 330 s ..., never held for hours; a hit clears the streak."""
        dc = FakeDc(status=404)
        lg = self.mk(dc)
        now = time.time()
        self.assertIsNone(await lg.get(37400))
        self.assertLessEqual(lg.missing[37400] - now, logos.MISS_STEPS[0] + 1)
        with mock.patch.object(logos.time, "time", return_value=now + 61):
            self.assertIsNone(await lg.get(37400))
            self.assertAlmostEqual(lg.missing[37400] - (now + 61), logos.MISS_STEPS[1], delta=1)
        self.assertEqual(dc.calls, 2)
        dc.status = 200
        with mock.patch.object(logos.time, "time", return_value=now + 61 + logos.MISS_STEPS[1] + 1):
            self.assertIsNotNone(await lg.get(37400))
        self.assertNotIn(37400, lg.misses)
        self.assertLessEqual(max(logos.MISS_STEPS), 3600)

    async def test_upstream_limited(self):
        """dev71: at most `upstream` logo fetches in flight (a burst of new thumbnails)."""
        live = peak = 0

        class Slow(FakeDc):
            async def get(self, path, **kw):
                nonlocal live, peak
                live += 1
                peak = max(peak, live)
                await asyncio.sleep(0.01)
                live -= 1
                return await super().get(path)

        lg = self.mk(Slow(), upstream=3)
        await asyncio.gather(*(lg.get(i) for i in range(12)))
        self.assertEqual(peak, 3)

    async def test_mem_lru(self):
        lg = self.mk(FakeDc(), mem_max=2)
        for i in (1, 2, 3):
            await lg.get(i)
        self.assertEqual(list(lg.mem), [2, 3])

    def test_routes(self):
        st = SimpleNamespace(logos=self.mk(FakeDc(exc=ConnectionError("x"))),
                             posters=self.mk(FakeDc(), sub="posters"))
        app = Starlette(routes=[Route("/api/logo/{lid:int}", main.logo),
                                Route("/api/vod/poster/{lid:int}", main.vod_poster)])
        app.state.logos, app.state.posters = st.logos, st.posters
        c = TestClient(app)
        r = c.get("/api/logo/7")
        self.assertEqual(r.status_code, 204)  # Dispatcharr down: no image, not a 500
        self.assertEqual(r.headers["cache-control"], "no-store")
        r = c.get("/api/vod/poster/9")
        self.assertEqual(r.status_code, 200)
        self.assertIn("immutable", r.headers["cache-control"])
        self.assertIn("max-age=2592000", r.headers["cache-control"])
        r2 = c.get("/api/vod/poster/9", headers={"If-None-Match": r.headers["etag"]})
        self.assertEqual((r2.status_code, r2.content), (304, b""))


if __name__ == "__main__":
    unittest.main()
