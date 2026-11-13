"""Movies/Series grid: new sorts (name_desc, added_asc) and the profile-scoped watch status filter (?ws=)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.requests import Request

from zapp import db, main
from zapp.catalog import SORTS, Catalog
from zapp.playback import Playback
from zapp.sync import progress_of

from test_progress import ROWS, FakeStats, prog_value


def ids(b):
    return [i["id"] for i in json.loads(b.raw)["items"]]


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, self.conn, None)
        self.s = Catalog(None, self.conn, None, kind="series")
        self.m.built_at = self.s.built_at = 1.0  # ready
        self.conn.executemany("INSERT INTO movies (id, name, sname, fname, year, added) VALUES (?,?,?,?,?,?)",
                              [(101, "Bee", "bee", "bee", 2001, 30), (102, "Ant", "ant", "ant", 2002, 10),
                               (103, "Cat", "cat", "cat", 2003, 20), (104, "Dog", "dog", "dog", 2004, None)])
        self.conn.executemany("INSERT INTO series (id, name, sname, fname, year, eps) VALUES (?,?,?,?,?,?)",
                              [(8, "One ep", "one ep", "one ep", 2001, 1), (9, "Long", "long", "long", 2002, 20),
                               (10, "Fresh", "fresh", "fresh", 2003, 5), (11, "No count", "no count", "no count",
                                                                       2004, None)])
        self.conn.commit()
        self.st = FakeStats(Path(self.tmp.name) / "z.db")
        self.pb = Playback(self.st)
        # AerioTV rows: movie 101 in progress, 102 finished; series 9 one done + one in progress, 8 done (1 ep)
        self.pb.set_aerio(progress_of(prog_value(ROWS))[1])

    async def asyncTearDown(self):
        await self.m.close()
        await self.s.close()
        self.st.conn.close()
        self.conn.close()
        self.tmp.cleanup()

    def _req(self, qs, path="/api/vod/movies"):
        state = SimpleNamespace(catalog=self.m, series=self.s, playback=self.pb,
                                posters=SimpleNamespace(prefetch=lambda p: None))
        return Request({"type": "http", "method": "GET", "path": path, "query_string": qs.encode(),
                        "headers": [], "app": SimpleNamespace(state=state)})


class Sorts(Base):
    async def test_new_sorts(self):
        self.assertIn("name_desc", SORTS)
        self.assertIn("added_asc", SORTS)
        self.assertEqual(ids(self.m.list(sort="name_desc")), [104, 103, 101, 102])
        self.assertEqual(ids(self.m.list(sort="name")), [102, 101, 103, 104])
        self.assertEqual(ids(self.m.list(sort="added_asc")), [102, 103, 101, 104])  # no date last
        self.assertEqual(ids(self.m.list(sort="added")), [101, 103, 102, 104])

    async def test_series_name_desc(self):
        self.assertEqual(ids(self.s.list(sort="name_desc")), [8, 11, 9, 10])

    async def test_unknown_sort_falls_back(self):
        r = await main._vod_list(self._req("sort=bogus"), "movie")
        self.assertEqual([i["id"] for i in json.loads(r.body)["items"]], [104, 103, 102, 101])  # year desc


class Watch(Base):
    async def test_marks(self):
        mk = self.pb.watch_marks()
        self.assertEqual(json.loads(mk["movie"]), {"101": 0, "102": 1})
        self.assertEqual(json.loads(mk["series"]), {"9": 1, "8": 1})
        self.assertIs(self.pb.watch_marks(), mk)  # cached
        self.pb.report("movie", 103, None, 3000.0, 6000.0)
        self.assertEqual(json.loads(self.pb.watch_marks()["movie"])["103"], 0)  # progress change drops it

    async def _ids(self, qs, kind="movie"):
        r = await main._vod_list(self._req(qs, f"/api/vod/{kind}"), kind)
        return sorted(i["id"] for i in json.loads(r.body)["items"])

    async def test_movies(self):
        self.assertEqual(await self._ids("ws=watched"), [102])
        self.assertEqual(await self._ids("ws=progress"), [101])
        self.assertEqual(await self._ids("ws=unwatched"), [103, 104])
        self.assertEqual(await self._ids("ws=bogus"), [101, 102, 103, 104])
        self.assertEqual(await self._ids("ws=unwatched&sort=name_desc&min_rating=0"), [103, 104])

    async def test_series(self):
        self.assertEqual(await self._ids("ws=watched", "series"), [8])  # all its episodes done
        self.assertEqual(await self._ids("ws=progress", "series"), [9])
        self.assertEqual(await self._ids("ws=unwatched", "series"), [10, 11])

    async def test_memo_follows_progress(self):
        self.assertEqual(await self._ids("ws=unwatched"), [103, 104])
        self.pb.report("movie", 103, None, 3000.0, 6000.0)  # now in progress
        self.assertEqual(await self._ids("ws=unwatched"), [104])
        self.assertEqual(await self._ids("ws=progress"), [101, 103])

    async def test_profile_scoped(self):
        self.pb.report("movie", 104, None, 3000.0, 6000.0, pid=2)
        self.assertEqual(json.loads(self.pb.watch_marks(2)["movie"]), {"104": 0})  # no AerioTV rows on profile 2
        self.assertNotIn("104", json.loads(self.pb.watch_marks()["movie"]))


if __name__ == "__main__":
    unittest.main()
