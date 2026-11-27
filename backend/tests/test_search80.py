"""dev80: Movies / Series grid search matches like the Dashboard search box. One query cleanup (search.clean_q) and
one matcher (search.fold + themes.ranked) for both; a grid search with filters on reports the matches the filters
hide ("all"), so a title the Dashboard box finds is never silently missing from the grid. No network."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.requests import Request

from zapp import db, main
from zapp.catalog import Catalog
from zapp.certs import SCHEMA as CERT_SCHEMA
from zapp.search import MAX_Q, Search, clean_q, fold
from zapp.themes import Themes

TITLES = [
    (1, "Checkin' It Twice", 2023, 6.6, 501),
    (2, "Don't Think Twice", 2016, 6.8, 502),
    (3, "Spider-Man: No Way Home", 2021, 8.0, 503),
    (4, "Fast & Furious 6", 2013, 7.0, 504),
    (5, "Amélie", 2001, 8.3, 505),
    (6, "2001: A Space Odyssey", 1968, 8.5, 506),
    (7, "Twice Upon a Time", 1983, 5.0, 507),
    (8, "Pokémon: The First Movie", 1998, 6.0, 508),
]

# query -> movie id it must find (both search fields, both search paths)
CASES = {
    "Checkin' It Twice": 1,
    "Checkin It Twice": 1,
    "Checkin’ It Twice": 1,  # curly apostrophe (phone / TV keyboards)
    "checkin' it twice": 1,
    "CHECKIN IT TWICE": 1,
    "  Checkin'   It  Twice ": 1,  # stray spaces
    "checkin": 1,  # partial words
    "it twi": 1,
    "Don't Think": 2,
    "spider-man: no way": 3,
    "spider man no way home": 3,
    "Fast & Furious": 4,
    "fast furious 6": 4,
    "amelie": 5,
    "AMÉLIE": 5,
    "2001: a space": 6,
    "pokemon the first": 8,
}


class Base(unittest.IsolatedAsyncioTestCase):
    themed = False

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.conn.executescript(CERT_SCHEMA[0] + ";" + CERT_SCHEMA[1])
        self.m = Catalog(None, self.conn, None)
        self.s = Catalog(None, self.conn, None, kind="series")
        for c in (self.m, self.s):
            c.loop.cancel()
            c.built_at = 1.0  # ready
        ins = "INSERT INTO movies (id, name, sname, fname, year, rating, tmdb_id, pop) VALUES (?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins, [(i, n, n.casefold(), fold(n), y, r, t, 10 - i) for i, n, y, r, t in TITLES])
        self.conn.execute("INSERT INTO series (id, name, sname, fname, year) VALUES (20, 'Twice Told', 'twice told', "
                          "'twice told', 2001)")
        self.conn.execute("INSERT INTO categories (id, name, enabled, ord) VALUES (1, 'Holiday', 1, 1), (2, 'Other', 1, 2)")
        self.conn.executemany("INSERT INTO movie_cats (movie, cat) VALUES (?, ?)", [(1, 2), (2, 1), (7, 1)])
        self.conn.execute("INSERT INTO vod_cert (kind, tmdb_id, cert, rank) VALUES ('movie', 501, 'G', 1), "
                          "('movie', 507, 'R', 4)")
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

    async def http(self, qs, path="/api/vod/movies"):
        state = SimpleNamespace(catalog=self.m, series=self.s, posters=SimpleNamespace(prefetch=lambda p: None))
        req = Request({"type": "http", "method": "GET", "path": path, "query_string": qs.encode(), "headers": [],
                       "app": SimpleNamespace(state=state)})
        return json.loads((await main._vod_list(req, "movie")).body)


class CleanQ(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(clean_q("  Checkin'   It\tTwice \n"), "Checkin' It Twice")
        self.assertEqual(clean_q(None), "")
        self.assertEqual(len(clean_q("x" * 500)), MAX_Q)

    def test_fold_apostrophes_agree(self):
        self.assertEqual(fold("Checkin' It Twice"), "checkin it twice")
        self.assertEqual(fold("Checkin’ It Twice"), fold("Checkin' It Twice"))
        self.assertEqual(fold("Checkin It Twice"), fold("Checkin' It Twice"))


class PlainMatch(Base):
    """Theme index not built yet: both fields use the folded-name LIKE."""

    async def test_grid_and_box_find_the_same(self):
        for q, want in CASES.items():
            g = self.grid(q=clean_q(q))
            total, items = self.box(q)
            with self.subTest(q=q):
                self.assertIn(want, [i["id"] for i in g["items"]])
                self.assertIn(want, [i["id"] for i in items])
                self.assertEqual(g["count"], total)
                self.assertNotIn("all", g)  # no filters: nothing hidden

    async def test_http_grid_cleans_like_the_box(self):
        d = await self.http("q=%20%20Checkin%27%20%20%20It%20Twice%20&sort=relevance")
        self.assertEqual([i["id"] for i in d["items"]], [1])
        d2 = await self.http("q=Checkin%E2%80%99+It+Twice&sort=name")
        self.assertEqual([i["id"] for i in d2["items"]], [1])


class ThemedMatch(PlainMatch):
    """Theme index built: both fields rank through themes.ranked."""
    themed = True

    async def test_words_apart(self):
        # a skipped word ("a"): only the theme index (FTS words) matches it, on both fields alike
        g = self.grid(q="2001 space odyssey")
        self.assertIn(6, [i["id"] for i in g["items"]])
        self.assertEqual(g["count"], self.box("2001 space odyssey")[0])

    async def test_relevance_with_filters_keeps_rank_order(self):
        rk = self.t.ranked("movie", "twice")[1]
        g = self.grid(q="twice", category="Holiday")
        self.assertEqual([i["id"] for i in g["items"]], [i for i in rk if i in (2, 7)])
        self.assertEqual(g["count"], 2)
        self.assertEqual(self.grid(q="twice", category="Holiday", page=2)["items"], [])

    async def test_index_is_on(self):
        self.assertTrue(self.t.ready("movie"))
        self.assertIsNotNone(self.t.ranked("movie", "Checkin' It Twice"))


class HiddenByFilters(Base):
    """The user report: a sticky filter (watch status, rating, category, years...) hid the title on the grid."""

    async def test_watch_filter_reports_hidden_matches(self):
        marks = json.dumps({"1": 1})  # finished yesterday
        g = self.grid(q="Checkin' It Twice", ws="unwatched", marks=marks)
        self.assertEqual(g["count"], 0)
        self.assertEqual(g["all"], 1)  # the Dashboard box finds it: the grid says so
        self.assertEqual(self.grid(q="Checkin' It Twice", ws="watched", marks=marks).get("all"), None)

    async def test_rating_year_genre_category(self):
        self.assertEqual(self.grid(q="twice", min_rating=7)["all"], 3)
        self.assertEqual(self.grid(q="twice", year_from=2020)["all"], 3)
        g = self.grid(q="twice", category="Holiday")
        self.assertEqual((g["count"], g["all"]), (2, 3))
        self.assertEqual(self.grid(q="twice", genres=("Drama",))["all"], 3)
        self.assertEqual(self.grid(q="twice", sort="year", year_to=1990)["all"], 3)

    async def test_no_hint_without_query_or_when_nothing_hidden(self):
        self.assertNotIn("all", self.grid(sort="year", min_rating=7))
        self.assertNotIn("all", self.grid(q="spider", min_rating=7))  # its one match passes the filter

    async def test_kid_cap_is_not_a_filter(self):
        # a kid profile: refused titles never count, not even in the hint
        g = self.grid(q="twice", cap=1, min_rating=7)
        self.assertEqual((g["count"], g.get("all")), (0, 1))
        self.assertNotIn("all", self.grid(q="twice", cap=1))


class HiddenThemed(HiddenByFilters):
    themed = True


if __name__ == "__main__":
    unittest.main()
