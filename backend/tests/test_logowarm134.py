"""dev134: channel logos are warmed in the background after the channel list loads (remote thumbnails render on
first ask, slower than Dispatcharr waits), few at once, misses retried with backoff, old copies refreshed ahead."""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from zapp import logos
from zapp.channels import Channels
from zapp.logos import Logos


class Fetch:
    """fetch= stand-in: per-id status, counts calls and the most in flight at once."""

    def __init__(self, status=None):
        self.status = status or {}
        self.calls = []
        self.now = self.peak = 0

    async def __call__(self, lid):
        self.calls.append(lid)
        self.now += 1
        self.peak = max(self.peak, self.now)
        await asyncio.sleep(0.01)
        self.now -= 1
        return self.status.get(lid, 200), b"PNG" * 10, "image/png"


class Warm(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = [mock.patch.object(logos, "WARM_DELAY", 0), mock.patch.object(logos, "WARM_RETRY", (0, 0, 0))]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def mk(self, f):
        return Logos(None, Path(self.tmp.name), fetch=f)

    async def run_warm(self, lg, lids):
        lg.warm(lids)
        await lg.warm_task

    async def test_fetches_absent_low_concurrency(self):
        f = Fetch()
        lg = self.mk(f)
        await self.run_warm(lg, list(range(1, 11)) + [None, 0])
        self.assertEqual(sorted(f.calls), list(range(1, 11)))  # no id / 0 skipped
        self.assertLessEqual(f.peak, logos.WARM_CONC)
        for i in range(1, 11):
            self.assertIsNotNone(lg._disk_get(i))

    async def test_cached_on_disk_skipped(self):
        f = Fetch()
        lg = self.mk(f)
        lg._disk_put(3, b"x", "image/png")
        await self.run_warm(lg, [3, 4])
        self.assertEqual(f.calls, [4])

    async def test_miss_retried_then_given_up(self):
        f = Fetch({7: 404})
        lg = self.mk(f)
        with mock.patch.object(lg, "_missing", return_value=False):  # holds tested apart; here: the retry rounds
            await self.run_warm(lg, [6, 7])
        self.assertEqual(f.calls.count(6), 1)
        self.assertEqual(f.calls.count(7), len(logos.WARM_RETRY) + 1)

    async def test_miss_hold_respected(self):
        """A logo under a "no image" hold is not fetched by the warm pass (no hammering)."""
        f = Fetch({7: 404})
        lg = self.mk(f)
        await self.run_warm(lg, [7])
        self.assertEqual(f.calls, [7])  # first miss holds MISS_STEPS[0] s: retries inside it are free

    async def test_old_copy_refreshed_failure_keeps_it(self):
        f = Fetch({8: 404})
        lg = self.mk(f)
        lg._disk_put(8, b"old", "image/png")
        lg._disk_put(9, b"old", "image/png")
        old = time.time() - (logos.DISK_TTL - logos.WARM_AHEAD) - 60
        for i in (8, 9):
            os.utime(lg.dir / f"{i}.png", (old, old))
        await self.run_warm(lg, [8, 9])
        self.assertEqual(f.calls.count(9), 1)
        self.assertEqual(lg._disk_get(9)[0], b"PNG" * 10)  # refreshed
        self.assertNotIn(8, lg.missing)  # failed refresh: no hold, the old copy is still served
        self.assertEqual((await lg.get(8))[0], b"old")

    async def test_one_pass_at_a_time_and_throttled(self):
        f = Fetch()
        lg = self.mk(f)
        lg.warm([1, 2])
        t = lg.warm_task
        lg.warm([2, 1])  # same ids while running: same pass
        self.assertIs(lg.warm_task, t)
        await t
        lg.warm([1, 2])  # same ids again soon: no new pass
        self.assertIs(lg.warm_task, t)
        lg.warm([1, 2, 3])  # changed: new pass, only the new id fetched
        await lg.warm_task
        self.assertEqual(sorted(f.calls), [1, 2, 3])

    async def test_changed_list_cancels_running_pass_and_close(self):
        f = Fetch()
        lg = self.mk(f)
        with mock.patch.object(logos, "WARM_DELAY", 30):
            lg.warm([1])
            t = lg.warm_task
            lg.warm([1, 2])
            await asyncio.sleep(0)
            self.assertTrue(t.cancelled())
            await lg.close()
        self.assertTrue(lg.warm_task.done())
        self.assertEqual(f.calls, [])

    async def test_user_fetch_shared_with_warm(self):
        f = Fetch()
        lg = self.mk(f)
        lg.warm([5])
        await asyncio.sleep(0.005)
        self.assertIsNotNone(await lg.get(5))
        await lg.warm_task
        self.assertEqual(f.calls, [5])


class Hook(unittest.IsolatedAsyncioTestCase):
    def test_boot_task_is_plain_coroutine(self):
        """dev134 deploy slip: the lifespan decorator landed on _logo_boot (startup failed). Keep them apart."""
        import inspect
        from zapp import main
        self.assertTrue(inspect.iscoroutinefunction(main._logo_boot))
        self.assertFalse(inspect.iscoroutinefunction(main.lifespan))  # asynccontextmanager wrapper

    async def test_channels_set_calls_warm(self):
        ch = Channels(None, None)
        got = []
        ch.on_logos = lambda ids: got.extend(ids)
        ch._set({"channels": [{"id": 1, "logo_id": 10}, {"id": 2, "logo_id": None}], "groups": []}, time.time())
        self.assertEqual(got, [10, None])

    async def test_hook_error_does_not_break(self):
        ch = Channels(None, None)
        ch.on_logos = lambda ids: 1 / 0
        ch._set({"channels": [{"id": 1, "logo_id": 10}], "groups": []}, time.time())
        self.assertIn(1, ch.by_id)


if __name__ == "__main__":
    unittest.main()
