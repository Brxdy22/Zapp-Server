"""dev80.1: apostrophe-insensitive search. "Dont" finds "Don't" (straight, curly, modifier-letter, acute apostrophes),
"OBrien" finds "O'Brien", "Marys" finds "Mary's"; old-style queries ("don t") and titles folded before dev80.1
(fname "don t", until the next catalog build) still match. Movies / Series grids, Dashboard box, people. No network."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db
from zapp.catalog import Catalog
from zapp.certs import SCHEMA as CERT_SCHEMA
from zapp.search import Search, clean_q, fold, fold_fts, fold_split, qforms
from zapp.themes import SCHEMA as THEMES_SCHEMA, Themes

TITLES = [
    (1, "Don't Stop Believin'", 6.6, 501),
    (2, "Dont Look Up", 7.2, 502),
    (3, "I've Got You", 5.0, 503),
    (4, "It's a Wonderful Life", 8.6, 504),
    (5, "Mary's Kitchen", 6.0, 505),
    (6, "Conan O’Brien Can’t Stop", 7.0, 506),
    (7, "Rock'n Roll High", 5.5, 507),
    (8, "Don Tomasso", 5.0, 508),
    (9, "Checkin’ It Twice", 6.6, 509),
    (10, "The Donʼt Club", 5.0, 510),  # U+02BC modifier letter apostrophe
    (11, "Shark Bay", 6.0, 511),
]

# query -> movie id it must find
CASES = {
    "dont": 1, "don't": 1, "don’t": 1, "Don´t": 1, "DONT STOP": 1, "dont stop": 1, "don't stop": 1, "don t stop": 1,
    "don t": 1, "believin": 1, "dont look": 2, "don't look up": 2, "ive": 3, "i've got": 3, "i ve got": 3, "its a": 4,
    "it's a wonderful": 4, "marys": 5, "mary's kitchen": 5, "mary s kitchen": 5, "obrien": 6, "o'brien": 6,
    "o brien": 6, "OBrien": 6, "conan obrien cant": 6, "brien": 6, "rock n roll": 7, "rock'n roll": 7,
    "rock 'n' roll": 7, "checkin it twice": 9, "checkin' it twice": 9, "the dont club": 10, "the don't club": 10,
    "don tom": 8,
}


class FoldTest(unittest.TestCase):
    def test_apostrophes_dropped(self):
        for s in ("Don't", "Don’t", "Don‘t", "Donʼt", "Don´t", "Don`t", "Don＇t", "Dont", "DON'T"):
            with self.subTest(s=s):
                self.assertEqual(fold(s), "dont")
        self.assertEqual(fold("Don’t Stop"), "dont stop")
        self.assertEqual(fold("O'Brien"), fold("OBrien"))
        self.assertEqual(fold("Mary's"), "marys")
        self.assertEqual(fold("I've"), "ive")
        self.assertEqual(fold("It's"), "its")
        self.assertEqual(fold("Checkin' It Twice"), "checkin it twice")
        self.assertEqual(fold("Amélie's Café"), "amelies cafe")
        for s in ("Rock'n Roll", "Rock'n'Roll", "Rock 'n' Roll", "Rock n Roll", "Rock’n’Roll"):
            with self.subTest(s=s):
                self.assertEqual(fold(s), "rock n roll")

    def test_other_rules_unchanged(self):
        self.assertEqual(fold("Télé-Ciné  5!"), "tele cine 5")
        self.assertEqual(fold("Spider-Man: No Way Home"), "spider man no way home")
        self.assertEqual(fold("My_Movié"), "my_movie")
        self.assertEqual(fold("Москва"), "москва")

    def test_fold_split_is_the_old_rule(self):
        self.assertEqual(fold_split("Don't Stop"), "don t stop")
        self.assertEqual(fold_split("Don’t"), "don t")
        self.assertEqual(fold_split("Télé-Ciné 5"), "tele cine 5")

    def test_fold_fts_keeps_split_words(self):
        self.assertEqual(fold_fts("Conan O'Brien"), "conan obrien o brien")
        self.assertEqual(fold_fts("Shark Bay"), "shark bay")
        self.assertEqual(fold_fts(""), "")

    def test_qforms(self):
        self.assertEqual(qforms("dont"), ("dont",))
        self.assertEqual(qforms("star wars"), ("star wars",))  # the usual case: one form, same SQL as before
        self.assertEqual(qforms("don't"), ("dont", "don t"))
        self.assertEqual(qforms("don t"), ("don t", "dont"))
        self.assertEqual(qforms("don t stop"), ("don t stop", "dont stop"))
        self.assertEqual(qforms("mary s kitchen"), ("mary s kitchen", "marys kitchen"))
        self.assertEqual(qforms("o brien"), ("o brien", "obrien"))
        self.assertEqual(qforms("i ve got"), ("i ve got", "ive got"))
        # a half-typed last word is not an apostrophe: no extra form
        self.assertEqual(qforms("the man in t"), ("the man in t",))
        self.assertEqual(qforms("mary s"), ("mary s", "marys"))
        self.assertEqual(qforms("i m"), ("i m",))
        self.assertEqual(qforms("you re"), ("you re", "youre"))
        self.assertEqual(qforms(""), ())
        self.assertEqual(qforms("''"), ())


class Base(unittest.IsolatedAsyncioTestCase):
    themed = False
    stale = False  # fname as stored before dev80.1 (fold_split), i.e. before the next catalog build

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.conn.executescript(CERT_SCHEMA[0] + ";" + CERT_SCHEMA[1])
        self.conn.executescript(THEMES_SCHEMA)
        self.m = Catalog(None, self.conn, None)
        self.s = Catalog(None, self.conn, None, kind="series")
        for c in (self.m, self.s):
            c.loop.cancel()
            c.built_at = 1.0
        f = fold_split if self.stale else fold
        ins = "INSERT INTO movies (id, name, sname, fname, year, rating, tmdb_id, pop) VALUES (?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins, [(i, n, n.casefold(), f(n), 2000, r, t, 20 - i) for i, n, r, t in TITLES])
        text = "INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, alt, keywords, people, coll, plot) VALUES (?,?,1,1,?,?,?,?,?)"
        self.conn.executemany(text, [
            ("movie", 511, "", "shark", json.dumps([[77, "Conan O'Brien", None, "a"], [78, "Vincent D’Onofrio", None, "a"]]),
             "", "They can't leave the island."),
        ])
        self.conn.commit()
        self.t = None
        if self.themed:
            self.t = Themes(self.conn, None, {"movie": self.m, "series": self.s})
            self.t.sync()
        self.search = Search(SimpleNamespace(catalog=self.m, series=self.s, themes=self.t, channels=None))

    async def asyncTearDown(self):
        if self.t is not None:
            await self.t.close()
        await self.m.close()
        await self.s.close()
        self.conn.close()
        self.tmp.cleanup()

    def grid(self, **kw):
        return json.loads(self.m.list(**{"sort": "relevance", **kw}).raw)

    def box(self, q):
        return self.search.vod(self.m, clean_q(q))


class PlainApostrophes(Base):
    """No theme index: folded-name LIKE on every form."""

    async def test_cases(self):
        for q, want in CASES.items():
            if q == "brien" and not self.themed:
                want = 6  # substring of 'obrien'
            g = self.grid(q=clean_q(q))
            total, items = self.box(q)
            with self.subTest(q=q):
                self.assertIn(want, [i["id"] for i in g["items"]])
                self.assertIn(want, [i["id"] for i in items])
                self.assertEqual(g["count"], total)

    async def test_prefix_first(self):
        # "dont" puts both Don't / Dont titles first (prefix), the substring hit later
        ids = [i["id"] for i in self.box("dont")[1]]
        self.assertEqual(set(ids[:2]), {1, 2})
        self.assertIn(10, ids)
        self.assertNotIn(8, ids)  # "Don Tomasso" is not "dont"

    async def test_old_style_query_keeps_its_matches(self):
        # before dev80.1 "don t" matched "Don Tomasso" too (substring "don t"): still does
        self.assertIn(8, [i["id"] for i in self.box("don t")[1]])
        self.assertIn(8, [i["id"] for i in self.box("don't")[1]])

    async def test_filters_and_hint(self):
        g = self.grid(q="dont", min_rating=7)
        self.assertEqual([i["id"] for i in g["items"]], [2])
        self.assertEqual(g["all"], 3)


class ThemedApostrophes(PlainApostrophes):
    themed = True

    async def test_ranked_tiers(self):
        rk = self.t.ranked("movie", "dont")
        tier = dict(zip(rk[1], rk[2]))
        self.assertEqual((tier[1], tier[2]), (0, 0))
        self.assertIn(10, tier)

    async def test_plot_and_people_words(self):
        # FTS docs: plot "can't" and cast "O'Brien" match folded and split spellings
        for q in ("cant leave", "can't leave", "obrien", "o'brien", "brien", "donofrio", "d'onofrio"):
            with self.subTest(q=q):
                self.assertIn(11, self.t.ranked("movie", q)[1])

    async def test_people_box(self):
        for q in ("obrien", "o'brien", "o brien", "OBrien", "conan obrien", "conan o’brien", "donofrio",
                  "vincent d'onofrio", "brien"):
            with self.subTest(q=q):
                total, items = self.t.people(q, 5)
                self.assertTrue(any(p["id"] in (77, 78) for p in items), (q, items))

    async def test_index_steady(self):
        self.assertEqual(self.t.sync(), 0)


class StaleFname(PlainApostrophes):
    """Titles folded the old way (deployed before the next catalog build): apostrophe queries still match."""
    stale = True

    async def test_cases(self):
        for q in ("don't", "don’t", "don't stop", "don t stop", "don t", "mary's kitchen", "o'brien", "checkin' it twice",
                  "the don't club"):
            with self.subTest(q=q):
                self.assertTrue(self.box(q)[0] > 0)

    async def test_prefix_first(self):
        pass

    async def test_filters_and_hint(self):
        pass


class StaleThemed(StaleFname):
    """Old fname + theme index rebuilt (FOLD_V): the plain spelling ("dont") already matches through the FTS docs."""
    themed = True

    async def test_new_spelling_via_index(self):
        for q in ("dont", "dont stop", "marys", "obrien", "ive got"):
            with self.subTest(q=q):
                self.assertTrue(self.box(q)[0] > 0)


class ChannelsAndSlugs(unittest.TestCase):
    def test_channels(self):
        chans = [{"id": 1, "name": "Nick's Kids", "number": 5}, {"id": 2, "name": "O’Brien TV", "number": 6},
                 {"id": 3, "name": "Nickel", "number": 7}]
        s = Search(SimpleNamespace())
        data = {"channels": chans}
        for q, want in (("nicks", 1), ("nick's", 1), ("nick s", 1), ("obrien", 2), ("o'brien", 2), ("o brien", 2)):
            with self.subTest(q=q):
                self.assertIn(want, [c["id"] for c in s.channels(data, q)[1]])
        self.assertEqual([c["id"] for c in s.channels(data, "nick")[1]], [1, 3])

    def test_collection_slug_unchanged(self):
        import re
        self.assertEqual(re.sub(r"[^a-z0-9]+", "-", fold_split("Ocean's Collection")).strip("-"), "ocean-s-collection")


if __name__ == "__main__":
    unittest.main()
