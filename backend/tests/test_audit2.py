"""Pitfall audit 2: EPG fetch backoff, favourites / hidden marks follow a re-made channel (uuid / tvg_id),
tiny resume reports never replace a real spot. No network."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from zapp import db
from zapp.channels import Channels, remap_ids
from zapp.guide import Guide, retry_in
from zapp.playback import Playback

from test_progress import FakeStats


class Backoff(unittest.TestCase):
    def test_retry_in(self):
        self.assertEqual([retry_in(n) for n in (0, 1, 2, 3, 5, 9)], [60, 60, 120, 240, 900, 900])

    def test_dead_epg_not_asked_per_load(self):
        class Dc:
            n = 0

            async def get(self, *a, **kw):
                Dc.n += 1
                raise RuntimeError("down")

        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        g = Guide(Dc(), None, conn)

        async def go():
            for _ in range(5):
                with self.assertRaises(Exception):
                    await g.body(12)
        asyncio.run(go())
        self.assertEqual(Dc.n, 1)  # one fetch, then backing off
        self.assertGreater(g.next_try, time.time() + 50)
        conn.close()
        tmp.cleanup()


class Remap(unittest.TestCase):
    def test_pure(self):
        chans = [{"id": 10, "uuid": "u1", "tvg_id": "a"}, {"id": 11, "uuid": "u2", "tvg_id": "b"},
                 {"id": 12, "uuid": "u3", "tvg_id": "b"}]
        self.assertEqual(remap_ids({1: ("u1", "x")}, chans), {1: 10})  # uuid
        self.assertEqual(remap_ids({2: ("gone", "a")}, chans), {2: 10})  # tvg_id
        self.assertEqual(remap_ids({3: ("gone", "b")}, chans), {})  # ambiguous tvg_id
        self.assertEqual(remap_ids({4: ("gone", None)}, chans), {})

    def test_refresh_moves_favourites(self):
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        lists = {"chans": [{"id": 1, "uuid": "u1", "name": "A", "tvg_id": "a.tv"},
                           {"id": 2, "uuid": "u2", "name": "B", "tvg_id": "b.tv"}]}

        class Dc:
            async def get_json(self, path, **kw):
                return lists["chans"] if "channels/channels" in path else [{"id": 0, "name": "G"}]

        ch = Channels(Dc(), conn)
        asyncio.run(ch.refresh())
        conn.executemany("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (?, ?, ?)",
                         [(1, 1, 0), (1, 2, 1), (2, 2, 0)])
        conn.commit()
        # Dispatcharr: channel 1 deleted + made again (id 7, new uuid, same tvg_id); 2 deleted for good
        lists["chans"] = [{"id": 7, "uuid": "u9", "name": "A", "tvg_id": "a.tv"}]
        asyncio.run(ch.refresh())
        got = sorted(conn.execute("SELECT profile_id, channel_id, pos FROM favourites"))
        self.assertEqual(got, [(1, 2, 1), (1, 7, 0), (2, 2, 0)])  # 2 stays (it may come back)
        conn.close()
        tmp.cleanup()


class TinyResume(unittest.TestCase):
    def test_tiny_keeps_spot(self):
        tmp = tempfile.TemporaryDirectory()
        st = FakeStats(Path(tmp.name) / "z.db")
        pb = Playback(st)
        pb.report("movie", 5, None, 1200.0, 6000.0)
        pb.report("movie", 5, None, 0.0, 6000.0)
        pb.report("movie", 5, None, 4.0, 6000.0)
        self.assertEqual(pb.resume_of("movie", 5)["pos"], 1200)
        pb.report("movie", 5, None, 300.0, 6000.0)  # a real restart, later stopped
        self.assertEqual(pb.resume_of("movie", 5)["pos"], 300)
        pb.report("movie", 6, None, 3.0, 6000.0)  # nothing to keep: stored
        st.conn.close()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
