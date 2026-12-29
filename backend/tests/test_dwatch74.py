"""dev74 one sync: M3U account + VOD parts of the change watch (signals, settle, arm, saved signals, Settings
rebuild = dwatch.sync). Fakes only, no network."""
import asyncio
import sqlite3
import tempfile
import time
import types
import unittest
from pathlib import Path

from zapp import db, dwatch, settings
from zapp.dwatch import ACCTS, DWatch, acct_sig, vod_sig
from zapp.sources import Sources

from test_dwatch import DC, EPG, SUM, FakeSync, Part

MOV, SER = dwatch.VOD_PATHS["movie"], dwatch.VOD_PATHS["series"]


def acct(i=1, status="success", upd="t1", viewers=0, maxs=2, msg="ok"):
    return {"id": i, "name": f"Acct {i}", "status": status, "updated_at": upd, "is_active": True,
            "max_streams": maxs, "account_type": "XC", "server_url": f"http://host{i}.example", "last_message": msg,
            "profiles": [{"id": 10 + i, "is_active": True, "max_streams": maxs, "current_viewers": viewers}]}


def page(n, newest):
    return {"count": n, "results": [{"id": newest}] if n else []}


class FakeCat:
    """catalog.Catalog stand-in: reindex() starts a 'build' unless one runs."""
    def __init__(self, table, rows=()):
        self.k = types.SimpleNamespace(table=table)
        self.db = sqlite3.connect(":memory:")
        self.db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
        self.db.executemany(f"INSERT INTO {table} VALUES (?)", [(r,) for r in rows])
        self.ready = True
        self.running = False
        self.builds = 0

    def reindex(self):
        if self.running:
            return False
        self.builds += 1
        return True


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.dc = DC()
        self.dc.data.update({ACCTS: [acct()], MOV: page(3, 103), SER: page(2, 202)})
        self.cats = {"movie": FakeCat("movies", (101, 102, 103)), "series": FakeCat("series", (201, 202))}
        self.w = self.make()

    def make(self):
        return DWatch(self.dc, self.conn, Part(), Part(), FakeSync(), None, self.cats)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def slow(self, w=None):
        w = w or self.w
        for k in w.due:
            w.due[k] = 0.0  # due now (tests skip the clock)
        asyncio.run(w.slow_once())

    def vod(self, w=None):
        return asyncio.run((w or self.w).vod_part())

    def acct_(self, w=None):
        asyncio.run((w or self.w).acct_part())


class Moved(Base):
    """A category-only change (same count, same newest id): rebuild once it is seen twice."""

    def test_rebuild_after_two_equal_looks(self):
        seen = []
        c = self.cats["movie"]

        async def cats_moved():
            return dict(seen)
        c.cats_moved = cats_moved
        self.vod()
        self.assertEqual(c.builds, 0)
        seen[:] = [("|EN| X", 3)]
        self.assertEqual(self.vod(), [])
        self.assertEqual(self.w.slow["pending"], ["movie"])
        seen[:] = [("|EN| X", 0)]  # still being re-sorted
        self.assertEqual(self.vod(), [])
        self.assertEqual(self.vod(), ["movie"])
        self.assertEqual((c.builds, self.w.slow["pending"]), (1, []))


class Signals(unittest.TestCase):
    def test_acct_sig_ignores_viewers_and_messages(self):
        a, busy = acct_sig([acct()])
        self.assertFalse(busy)
        self.assertEqual(a, acct_sig([acct(viewers=2, msg="other")])[0])
        self.assertNotEqual(a, acct_sig([acct(upd="t2")])[0])
        self.assertNotEqual(a, acct_sig([acct(maxs=3)])[0])
        self.assertEqual(acct_sig([acct(status="parsing")])[1], True)
        self.assertEqual(acct_sig("bad"), acct_sig([]))

    def test_vod_sig(self):
        self.assertEqual(vod_sig(page(5, 9)), [5, 9])
        self.assertEqual(vod_sig(page(0, None)), [0, None])
        self.assertIsNone(vod_sig({"detail": "x"}))
        self.assertIsNone(vod_sig([]))


class Accounts(Base):
    def test_first_check_baseline_then_change_arms(self):
        self.acct_()
        self.assertFalse(self.w.armed)
        self.assertIsNotNone(self.w._load_sig("acct"))  # saved in meta
        self.acct_()
        self.assertFalse(self.w.armed)
        self.dc.data[ACCTS] = [acct(status="fetching", upd="t2")]
        self.acct_()
        self.assertTrue(self.w.armed and self.w.acct_busy)

    def test_change_while_away_caught_by_first_check_after_restart(self):
        self.acct_()
        self.dc.data[ACCTS] = [acct(upd="t9")]  # Zapp down / idle meanwhile
        w2 = self.make()  # restart: reads the saved signal
        self.acct_(w2)
        self.assertTrue(w2.armed)

    def test_feeds_sources_limits_and_providers(self):
        s = Sources(self.dc, types.SimpleNamespace(stored=lambda: {}), None, types.SimpleNamespace())
        self.w.sources = s
        self.acct_()
        self.assertEqual(s.limits, {1: 2})
        self.assertEqual(s.hosts, {1: "host1.example"})
        n = len(self.dc.calls)
        self.assertEqual(s.limit(1), 2)  # fresh: no read of its own
        self.assertEqual(asyncio.run(s.accounts()), [{"id": 1, "name": "Acct 1"}])
        self.assertEqual(len(self.dc.calls), n)  # providers list answered from the watch's read


class Vod(Base):
    def test_unchanged_index_baseline_no_build(self):
        self.assertEqual(self.vod(), [])  # no stored signal: local index matches Dispatcharr
        self.assertEqual(self.w._load_sig("vod"), {"movie": [3, 103], "series": [2, 202]})
        self.assertEqual(self.vod(), [])
        self.assertEqual((self.cats["movie"].builds, self.cats["series"].builds), (0, 0))
        self.assertGreater(self.w.due["vod"] - time.monotonic(), dwatch.VOD_SETTLE)  # unarmed: VOD_EVERY

    def test_id_churn_settles_then_rebuilds_changed_kind_only(self):
        self.vod()
        self.dc.data[MOV] = page(3, 999)  # same count, re-imported with new ids
        self.assertEqual(self.vod(), [])  # first sight: not settled yet
        self.assertEqual(self.w.status()["vod"]["pending"], ["movie"])
        self.assertLessEqual(self.w.due["vod"] - time.monotonic(), dwatch.VOD_SETTLE)
        self.assertEqual(self.vod(), ["movie"])  # two equal probes: rebuild
        self.assertEqual((self.cats["movie"].builds, self.cats["series"].builds), (1, 0))
        self.assertEqual(self.w._load_sig("vod")["movie"], [3, 999])
        self.assertEqual(self.vod(), [])  # applied: quiet
        self.assertEqual(self.cats["movie"].builds, 1)

    def test_still_moving_waits(self):
        self.vod()
        for n in (4, 5, 6):
            self.dc.data[MOV] = page(n, 100 + n)
            self.assertEqual(self.vod(), [])
        self.assertEqual(self.vod(), ["movie"])

    def test_busy_account_blocks_settle(self):
        self.vod()
        self.dc.data[MOV] = page(9, 109)
        self.w.acct_busy = True
        self.vod(), self.vod()
        self.assertEqual(self.cats["movie"].builds, 0)
        self.w.acct_busy = False
        self.assertEqual(self.vod(), ["movie"])

    def test_running_build_retried_next_probe(self):
        self.vod()
        self.dc.data[SER] = page(7, 207)
        self.cats["series"].running = True
        self.vod(), self.vod()
        self.assertEqual(self.w.status()["vod"]["pending"], ["series"])
        self.cats["series"].running = False
        self.assertEqual(self.vod(), ["series"])

    def test_saved_signal_catches_churn_while_away(self):
        self.vod()
        self.dc.data[MOV] = page(3, 555)
        w2 = self.make()  # restart
        self.vod(w2)
        self.assertEqual(w2.status()["vod"]["pending"], ["movie"])
        self.assertEqual(self.vod(w2), ["movie"])

    def test_no_stored_signal_stale_local_index_rebuilds(self):
        self.dc.data[MOV] = page(3, 777)  # first dev74 start, index already stale
        self.vod()
        self.assertEqual(self.vod(), ["movie"])
        self.assertEqual(self.cats["series"].builds, 0)

    def test_arm_holds_fast_probing(self):
        self.vod()
        self.w.arm()
        self.assertIsNone(self.w.prev)
        self.vod(), self.vod()  # equal, but the hold keeps it armed (the VOD refresh starts later)
        self.assertTrue(self.w.armed)
        self.assertLessEqual(self.w.due["vod"] - time.monotonic(), dwatch.VOD_SETTLE)
        self.w.armed -= dwatch.ARM_HOLD
        self.vod()
        self.assertFalse(self.w.armed)

    def test_account_change_then_vod_rebuild_end_to_end(self):
        self.slow()  # baselines
        self.dc.data[ACCTS] = [acct(status="parsing", upd="t2")]
        self.slow()
        self.assertTrue(self.w.armed)
        self.dc.data[MOV] = page(5, 105)
        self.dc.data[ACCTS] = [acct(status="success", upd="t3")]
        self.slow(), self.slow()
        self.assertEqual(self.cats["movie"].builds, 1)

    def test_probe_failure_backs_off_not_raises(self):
        self.dc.fail = RuntimeError("x")
        self.slow()
        self.assertEqual(self.w.sfails, 1)
        self.assertGreater(min(self.w.due.values()) - time.monotonic(), dwatch.ACCT_EVERY)
        self.assertEqual(self.w.status()["vod"]["error"], "RuntimeError")


class Schedule(Base):
    def test_no_startup_fetch_and_no_slow_on_request(self):
        async def go():
            self.w.start()
            await asyncio.sleep(0.05)
            await self.w.sync()  # the browser's POST /api/sync path
            await asyncio.sleep(0.05)
            await self.w.close()
        asyncio.run(go())
        self.assertNotIn(ACCTS, self.dc.calls)
        self.assertFalse({MOV, SER} & set(self.dc.calls))
        self.assertTrue({SUM, EPG} <= set(self.dc.calls))

    def test_idle_no_slow_calls(self):
        async def go():
            self.w.active -= dwatch.IDLE + 1
            for k in self.w.due:
                self.w.due[k] = 0.0
            self.w.start()
            await asyncio.sleep(0.05)
            await self.w.close()
        asyncio.run(go())
        self.assertEqual(self.dc.calls, [])

    def test_loop_runs_slow_parts_when_due(self):
        async def go():
            for k in self.w.due:
                self.w.due[k] = 0.0
            self.w.start()
            await asyncio.sleep(0.1)
            await self.w.close()
        asyncio.run(go())
        self.assertIn(ACCTS, self.dc.calls)
        self.assertIn(MOV, self.dc.calls)


class Rebuild(Base):
    def state(self):
        return types.SimpleNamespace(dwatch=self.w, channels=self.w.channels, guide=self.w.guide)

    def test_settings_reindex_is_dwatch_sync(self):
        self.w.channels.fetched = self.w.guide.fetched = 123

        async def go():
            r = await settings.reindex(self.state())
            await self.w._slow_task
            return r
        self.assertEqual(asyncio.run(go()), {"started": True})
        self.assertEqual((self.cats["movie"].builds, self.cats["series"].builds), (1, 1))
        self.assertEqual((self.w.channels.fetched, self.w.guide.fetched), (0, 0))
        self.assertEqual(self.w._load_sig("vod"), {"movie": [3, 103], "series": [2, 202]})  # what the build sees
        self.assertEqual(self.vod(), [])  # no second build for it
        self.assertEqual(self.cats["movie"].builds, 1)

    def test_reindex_while_building(self):
        for c in self.cats.values():
            c.running = True
        self.assertEqual(asyncio.run(settings.reindex(self.state())), {"started": False})


if __name__ == "__main__":
    unittest.main()
