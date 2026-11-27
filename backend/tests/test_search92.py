"""dev92: "Dont" finds "Don't" even when the stored fname is still the pre-dev80.1 split fold ("don t") and no
theme index is built: Catalog re-derives fname of apostrophe titles at startup (catalog.refold), non-destructive."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db
from zapp.catalog import Catalog, refold
from zapp.search import Search, clean_q, fold, fold_split

TITLES = [(1, "Don't Stop Believin'"), (2, "Dont Look Up"), (3, "Mary’s Kitchen"), (4, "Conan O'Brien Can't Stop"),
          (5, "Shark Bay"), (6, "Don Tomasso")]


class Refold(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        first = Catalog(None, self.conn, None)
        first.loop.cancel()
        await first.close()
        ins = "INSERT INTO movies (id, name, sname, fname, year, rating, tmdb_id, pop) VALUES (?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins, [(i, n, n.casefold(), fold_split(n), 2000, 6.0, 500 + i, 10 - i) for i, n in TITLES])
        self.conn.execute("DELETE FROM meta WHERE key LIKE '%_refold92'")  # a DB from before dev92
        self.conn.commit()
        self.m = Catalog(None, self.conn, None)  # a restart: startup re-folds the stale rows
        self.s = Catalog(None, self.conn, None, kind="series")
        for c in (self.m, self.s):
            c.loop.cancel()
            c.built_at = 1.0
        self.search = Search(SimpleNamespace(catalog=self.m, series=self.s, themes=None, channels=None))

    async def asyncTearDown(self):
        await self.m.close()
        await self.s.close()
        self.conn.close()
        self.tmp.cleanup()

    def fnames(self):
        return dict(self.conn.execute("SELECT id, fname FROM movies").fetchall())

    async def test_fname_refolded_names_kept(self):
        f = self.fnames()
        for i, n in TITLES:
            self.assertEqual(f[i], fold(n))
        names = dict(self.conn.execute("SELECT id, name FROM movies").fetchall())
        self.assertEqual(names, dict(TITLES))  # the source name is never touched

    async def test_idempotent(self):
        self.assertEqual(refold(self.conn, "movies"), 0)

    async def test_once_per_db(self):
        # flagged in meta: a later start skips the scan (every catalog build writes fold(name) itself)
        self.assertTrue(self.conn.execute("SELECT 1 FROM meta WHERE key='movies_refold92'").fetchone())
        self.conn.execute("UPDATE movies SET fname='don t stop believin' WHERE id=1")
        again = Catalog(None, self.conn, None)
        again.loop.cancel()
        await again.close()
        self.assertEqual(self.fnames()[1], "don t stop believin")

    async def test_plain_spelling_matches(self):
        for q, want in (("Dont", 1), ("dont stop", 1), ("don't", 1), ("Don’t Stop", 1), ("don t stop", 1),
                        ("marys", 3), ("obrien", 4), ("cant stop", 4), ("dont look", 2)):
            with self.subTest(q=q):
                total, items = self.search.vod(self.m, clean_q(q))
                self.assertIn(want, [i["id"] for i in items])
                g = json.loads(self.m.list(sort="relevance", q=clean_q(q)).raw)
                self.assertIn(want, [i["id"] for i in g["items"]])
        ids = [i["id"] for i in self.search.vod(self.m, "dont")[1]]
        self.assertEqual(set(ids[:2]), {1, 2})  # prefix tier again, not just a match
        self.assertNotIn(6, ids)

    async def test_refold_fast(self):
        # SNAPPY: startup cost on a big catalog (20k titles, 1 in 10 with an apostrophe) stays small
        names = [f"Title {i}" + ("'s Day" if i % 10 == 0 else "") for i in range(20000)]
        rows = [(100 + i, n, "", fold_split(n), 2000, 5.0, None, 0) for i, n in enumerate(names)]
        self.conn.executemany("INSERT INTO movies (id, name, sname, fname, year, rating, tmdb_id, pop) "
                              "VALUES (?,?,?,?,?,?,?,?)", rows)
        t = time.perf_counter()
        self.assertEqual(refold(self.conn, "movies"), 2000)  # only the stale apostrophe rows
        self.assertLess(time.perf_counter() - t, 1.0)
        t = time.perf_counter()
        self.assertEqual(refold(self.conn, "movies"), 0)
        self.assertLess(time.perf_counter() - t, 0.5)


if __name__ == "__main__":
    unittest.main()
