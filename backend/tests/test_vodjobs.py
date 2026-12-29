"""Download for later: queue, slot priority (preempted by a play, waits for a free account), limits, restart,
expiry, kid filter on the list, API gates. Fake upstream, no network."""
import asyncio
import time
import unittest

from zapp import auth, kids, kidvod, vod as zvod, vodjobs
from zapp.playback import Playback

from test_history import FakeStats
from test_vodfetch import DATA, SIZE, get, run, until


def queue(v):
    d = v.vcache.downloads = vodjobs.Downloads(v.vcache, v)
    return d


async def done(d, mid=5):
    for _ in range(400):
        await d.tick()
        if d.jobs[str(mid)]["state"] in ("ready", "failed"):
            return
        await asyncio.sleep(0.005)
    raise AssertionError("timeout")


def watching(v):
    d = queue(v)
    d.playback = Playback(FakeStats(":memory:"))
    return d, d.playback


class Watched(unittest.TestCase):
    """Delete on watched: only once watched, and only when nothing holds it."""

    def test_played_title_goes_after_release_not_before(self):
        async def f(v, up, store):
            d, pb = watching(v)
            await get(v, viewer="tv")
            await until(lambda: all(not e.refs for e in store.entries.values()))
            pb.report("movie", 5, None, 950, 1000)
            await d.drop_watched()
            self.assertEqual(len(store.entries), 1)  # the session is still open
            await v.release(5, "tv")
            await d.drop_watched()
            self.assertEqual(store.entries, {})
            self.assertEqual([p.name for p in store.root.iterdir() if p.name != "jobs.json"], [])
        run(f)

    def test_stopped_early_old_mark_and_other_profile_keep_it(self):
        async def f(v, up, store):
            d, pb = watching(v)
            pb.mark([("movie", 5, None)], True)  # watched before this copy was made: a rewatch
            await get(v, viewer="tv")
            await v.release(5, "tv")
            await until(lambda: all(not e.refs for e in store.entries.values()))
            await d.drop_watched()
            self.assertEqual(len(store.entries), 1)
            pb.report("movie", 5, None, 300, 1000)  # stopped early
            await d.drop_watched()
            self.assertEqual(len(store.entries), 1)
            pb.report("movie", 5, None, 300, 1000, pid=2)
            pb.mark([("movie", 5, None)], True)
            await d.drop_watched()
            self.assertEqual(len(store.entries), 1)  # profile 2 is part way through
            pb.mark([("movie", 5, None)], True, pid=2)
            await d.drop_watched()
            self.assertEqual(store.entries, {})
        run(f)

    def test_download_goes_when_every_saver_watched(self):
        async def f(v, up, store):
            d, pb = watching(v)
            d.add(5, "movie", 5, "Movie 5", pid=2)
            await done(d)
            pb.mark([("movie", 5, None)], True)  # somebody else watched it
            await d.drop_watched()
            self.assertEqual(len(store.entries), 1)
            d.add(5, "movie", 5, "Movie 5", pid=3)  # a second profile saves it too
            pb.mark([("movie", 5, None)], True, pid=2)
            await d.drop_watched()
            self.assertEqual(len(store.entries), 1)
            pb.mark([("movie", 5, None)], True, pid=3)
            await d.tick()
            self.assertEqual((store.entries, d.items()), ({}, []))
        run(f)

    def test_unfinished_download_is_kept(self):
        async def f(v, up, store):
            up.delay = 0.02
            d, pb = watching(v)
            d.add(5, "movie", 5, "Movie 5", pid=1)
            await d.tick()
            await until(lambda: d.run is not None and d.run.got > 100)
            await d.preempt("test")
            pb.mark([("movie", 5, None)], True)
            await d.drop_watched()
            self.assertEqual((len(store.entries), d.jobs["5"]["state"]), (1, "queued"))
        run(f)

    def test_folders_are_named_after_the_title(self):
        async def f(v, up, store):
            d = queue(v)
            d.add(5, "movie", 5, "Movie 5", pid=1)
            await done(d)
            e = next(iter(store.entries.values()))
            self.assertEqual(e.path.parent.name, "Movie 5 [5]")
            store.name(e, "")  # no title: stays
            old = store.open(1, "s", SIZE, mid=6)  # cached while its name was unknown
            self.assertEqual(old.path.parent.name, "6")
            await d.name_folders()
            self.assertEqual(old.path.parent.name, "Movie 6 [6]")
            self.assertFalse((store.root / "6").exists())
            self.assertEqual((await get(v))[2], DATA)
        run(f)

    def test_episode(self):
        async def f(v, up, store):
            d, pb = watching(v)
            e = store.open(1, "s", SIZE, mid="e7")
            d.playback.mark([("episode", 7, 9)], True)
            e.born -= 1
            await d.drop_watched()
            self.assertEqual(store.entries, {})
        run(f)


class Queue(unittest.TestCase):
    def test_download_then_play_from_disk(self):
        async def f(v, up, store):
            d = queue(v)
            d.add(5, "movie", 5, "Movie 5", pid=1)
            await done(d)
            self.assertEqual(d.items(1), [{"kind": "movie", "id": 5, "name": "Movie 5", "state": "ready", "pct": 100,
                                           "mine": True}])
            self.assertTrue(next(iter(store.entries.values())).pinned)
            n = len(up.opens)
            self.assertEqual((await get(v))[2], DATA)
            self.assertEqual(len(up.opens), n)
            self.assertTrue(await d.remove(5))
            self.assertEqual(d.items(), [])
        run(f)

    def test_play_preempts_at_once_and_it_resumes(self):
        async def f(v, up, store):
            up.delay = 0.03
            d = queue(v)
            d.add(5, "movie", 5, "Movie 5")
            await d.tick()
            await until(lambda: d.run is not None and d.run.got > 100)
            await v.source(6, "tv")  # any new play
            self.assertIsNone(d.run)
            self.assertEqual(d.jobs["5"]["state"], "queued")
            e = next(iter(store.entries.values()))
            self.assertEqual((e.refs, e.fetcher), (0, None))
            have = e.present()
            await d.tick()
            self.assertIsNone(d.run)  # held off
            await v.release(6, "tv")
            d.after = 0
            up.delay = 0.001
            await done(d)
            self.assertIn(f"bytes={have - 40}-", up.opens)
            self.assertEqual(e.read(0, SIZE), DATA)
        run(f)

    def test_playing_the_title_being_downloaded(self):
        async def f(v, up, store):
            up.delay = 0.02
            d = queue(v)
            d.add(5, "movie", 5, "Movie 5")
            await d.tick()
            await until(lambda: d.run is not None and d.run.got > 100)
            self.assertEqual((await get(v))[2], DATA)
            self.assertIsNone(d.run)
            self.assertEqual(d.jobs["5"]["state"], "queued")
        run(f)

    def test_cancelled_and_double_preempt_still_frees_the_slot(self):
        async def f(v, up, store):
            up.delay = 0.02
            d = queue(v)
            d.add(5, "movie", 5, "Movie 5")
            await d.tick()
            await until(lambda: d.run is not None and d.run.got > 100)
            a = asyncio.create_task(d.preempt("one"))
            await asyncio.sleep(0)
            a.cancel()
            await d.preempt("two")
            e = next(iter(store.entries.values()))
            self.assertEqual((e.refs, e.fetcher, d.jobs["5"]["state"]), (0, None, "queued"))
        run(f)

    def test_waits_while_the_account_is_used(self):
        async def f(v, up, store):
            d = queue(v)
            await v.source(6, "tv")
            d.after = 0
            d.add(5, "movie", 5, "Movie 5")
            v.limit = lambda a: 1
            await d.tick()
            self.assertEqual((d.run, up.opens), (None, []))
            v.limit = lambda a: None  # no known limit: only while nothing plays
            v.sources[6].account = 99
            await d.tick()
            self.assertEqual((d.run, up.opens), (None, []))
            v.limit = lambda a: 2  # a spare slot elsewhere
            await done(d)
        run(f)

    def test_refused_backs_off_then_fails_and_is_not_reported(self):
        async def f(v, up, store):
            d = queue(v)
            up.fail = [403] * 20
            d.add(5, "movie", 5, "Movie 5")
            await d.tick()
            j = d.jobs["5"]
            self.assertEqual((j["state"], j["tries"]), ("queued", 1))
            self.assertGreater(j["next"], time.time() + 50)
            await d.tick()
            self.assertEqual(len(up.opens), 1)  # never hammered
            for _ in range(len(vodjobs.LADDER)):
                j["next"] = 0
                await d.tick()
            self.assertEqual(j["state"], "failed")
            self.assertEqual((v.refused, v.pause5, v.down), ({}, {}, {}))
            d.add(5, "movie", 5, "Movie 5")  # retry button
            self.assertEqual((j["state"], j["tries"]), ("queued", 0))
        run(f)

    def test_no_room(self):
        async def f(v, up, store):
            d = queue(v)
            d.add(5, "movie", 5, "Movie 5")
            await d.tick()
            self.assertEqual(d.jobs["5"]["state"], "failed")
            store.keep_free = 1 << 62
            with self.assertRaises(vodjobs.NoRoom):
                d.add(6, "movie", 6, "Movie 6")
        run(f, cap=10)

    def test_restart_and_expiry(self):
        async def f(v, up, store):
            d = queue(v)
            d.add(5, "movie", 5, "Movie 5")
            await done(d)
            d.jobs["6"] = {"mid": 6, "kind": "movie", "id": 6, "name": "x", "state": "downloading", "added": 1}
            d.save()
            d2 = vodjobs.Downloads(v.vcache, v)
            self.assertEqual((d2.jobs["5"]["state"], d2.jobs["6"]["state"]), ("ready", "queued"))
            next(iter(store.entries.values())).used -= 4 * 86400
            d2._sweep()
            self.assertEqual((list(d2.jobs), store.entries), (["6"], {}))
        run(f)

    def test_kid_sees_only_allowed_titles(self):
        ok = kidvod.judge({5}, {70}, {})
        items = [{"kind": "movie", "id": 5}, {"kind": "movie", "id": 6}, {"kind": "episode", "id": 1, "sid": 70},
                 {"kind": "episode", "id": 2, "sid": 71}, {"kind": "episode", "id": 3}]
        self.assertEqual(kidvod.cut({"items": items}, ok)["items"], [items[0], items[2]])
        self.assertTrue("/api/vod/downloads".startswith(kidvod.FILTER))
        self.assertTrue(kidvod._ID.match("/api/vod/movies/6/download"))  # title gate: 403 when not allowed

    def test_clear_is_admin_only(self):
        self.assertTrue(auth.admin_only("/api/vod/cache", "DELETE"))
        self.assertTrue("/api/vod/cache".startswith(kids.DENY))
        self.assertFalse(auth.admin_only("/api/vod/movies/5/download", "POST"))


if __name__ == "__main__":
    unittest.main()
