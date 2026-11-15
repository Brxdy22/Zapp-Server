"""Dispatcharr change watch (dwatch.py) against fakes, plus FavSync.peek. No network."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from zapp import db, dwatch, sync
from zapp.dwatch import DWatch, backoff, epg_sig, interval
from zapp.sync import FavSync

SUM = "/api/channels/channels/summary/"
EPG = "/api/epg/sources/"


class DC:
    def __init__(self):
        self.data = {SUM: [{"id": 1, "name": "A"}], EPG: [{"id": 9, "status": "success", "updated_at": "t1"}]}
        self.fail = None
        self.calls = []
        self.down_since = None

    async def get(self, path, **kw):
        self.calls.append(path)
        req = httpx.Request("GET", "http://x" + path)
        if self.fail:
            raise self.fail
        if path not in self.data:
            return httpx.Response(404, json={}, request=req)
        return httpx.Response(200, content=json.dumps(self.data[path]).encode(), request=req)


class Part:
    def __init__(self):
        self.n = 0

    async def refresh(self):
        self.n += 1


class FakeSync:
    def __init__(self):
        self.remote = "a"
        self.seen = "a"
        self.runs = 0

    async def peek(self):
        return self.remote

    async def run(self):
        self.runs += 1
        self.seen = self.remote


class Watch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.dc, self.ch, self.gd, self.sy = DC(), Part(), Part(), FakeSync()
        self.w = DWatch(self.dc, self.conn, self.ch, self.gd, self.sy)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def once(self):
        return asyncio.run(self.w.run_once())

    def test_first_check_only_takes_hashes_then_quiet(self):
        self.once()
        self.once()
        self.assertEqual((self.ch.n, self.gd.n, self.sy.runs, self.w.rev), (0, 0, 0, 0))
        st = self.w.status()
        self.assertEqual(st["state"], "ok")
        self.assertGreater(st["ok"], 0)
        self.assertEqual(st["changed"], 0)

    def test_channel_change_reloads_channels_and_guide(self):
        self.once()
        self.dc.data[SUM] = [{"id": 1, "name": "A renamed"}]
        self.once()
        self.assertEqual((self.ch.n, self.gd.n, self.w.rev), (1, 1, 1))
        self.assertGreater(self.w.changed_at, 0)
        self.once()
        self.assertEqual((self.ch.n, self.gd.n), (1, 1))

    def test_epg_waits_while_refreshing_then_reloads_guide_only(self):
        self.once()
        self.dc.data[EPG] = [{"id": 9, "status": "parsing", "updated_at": "t2"}]
        self.once()
        self.assertEqual(self.gd.n, 0)
        self.dc.data[EPG] = [{"id": 9, "status": "success", "updated_at": "t2"}]
        self.once()
        self.assertEqual((self.ch.n, self.gd.n, self.w.rev), (0, 1, 1))

    def test_app_data_change_runs_favourites_sync(self):
        self.once()
        self.sy.remote = "b"
        self.once()
        self.assertEqual(self.sy.runs, 1)
        self.assertEqual(self.w.rev, 0)  # favourites have their own rev (FavSync)
        self.once()
        self.assertEqual(self.sy.runs, 1)

    def test_error_state_and_backoff(self):
        self.dc.fail = httpx.ConnectError("x")
        st = self.once()
        self.assertEqual((st["state"], st["error"]), ("error", "Dispatcharr unreachable"))
        self.once()
        self.assertEqual(self.w.fails, 2)
        self.dc.fail = None
        self.assertEqual(self.once()["state"], "ok")
        self.assertEqual(self.w.fails, 0)
        self.assertEqual(backoff(5, 0), 5)
        self.assertEqual(backoff(5, 1), 10)
        self.assertEqual(backoff(5, 3), 40)
        self.assertEqual(backoff(5, 20), dwatch.BACKOFF_MAX)
        self.assertEqual(backoff(3600, 2), 3600)  # never sooner than the chosen interval

    def test_modes(self):
        self.assertEqual(self.w.mode, "auto")
        self.assertEqual((interval("auto"), interval("1"), interval("60"), interval("off")), (5.0, 60.0, 3600.0, None))
        self.assertFalse(self.w.set_mode("2"))
        self.assertFalse(self.w.set_mode(None))
        self.assertTrue(self.w.set_mode("15"))
        self.assertEqual(DWatch(self.dc, self.conn).mode, "15")  # stored
        self.assertTrue(self.w.set_mode("off"))
        self.assertEqual(self.w.status()["state"], "off")

    def test_idle_loop_makes_no_calls(self):
        async def go():
            self.w.active -= dwatch.IDLE + 1  # nobody used Zapp for a while
            self.w.start()
            await asyncio.sleep(0.05)
            n = len(self.dc.calls)
            self.w.touch()  # a request: wakes it, checks at once
            await asyncio.sleep(0.05)
            await self.w.close()
            return n, len(self.dc.calls)
        idle, after = asyncio.run(go())
        self.assertEqual(idle, 0)
        self.assertGreater(after, 0)

    def test_epg_sig(self):
        a = epg_sig([{"id": 1, "status": "success", "updated_at": "x"}])
        self.assertEqual(a, epg_sig([{"id": 1, "status": "success", "updated_at": "x", "last_message": "other"}]))
        self.assertNotEqual(a, epg_sig([{"id": 1, "status": "success", "updated_at": "y"}]))
        self.assertIsNone(epg_sig([{"id": 1, "status": "fetching"}]))
        self.assertIsNone(epg_sig("bad"))


class Peek(unittest.TestCase):
    def test_peek_matches_seen_until_someone_else_writes(self):
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        path = f"{sync.BASE}viewer.aeriotv/"

        class D:
            store = {path: {"schemaVersion": 3, "categories": {"favorites": {"data": {"ids": [1]}}}}}

            async def get_json(self, p, **kw):
                return {"username": "Viewer"}

            async def get(self, p, **kw):
                req = httpx.Request("GET", "http://x" + p)
                if p in self.store:
                    return httpx.Response(200, content=json.dumps(self.store[p]).encode(), request=req)
                return httpx.Response(404, json={}, request=req)

        d = D()
        fs = FavSync(d, conn, "read")
        asyncio.run(fs.run())
        self.assertEqual(asyncio.run(fs.peek()), fs.seen)
        d.store[path] = {"schemaVersion": 3, "categories": {"favorites": {"data": {"ids": [1, 2]}}}}
        self.assertNotEqual(asyncio.run(fs.peek()), fs.seen)
        self.assertIsNone(asyncio.run(FavSync(d, conn, "off").peek()))
        conn.close()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
