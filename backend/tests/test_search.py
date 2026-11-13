"""Catalog search box (/api/search): channel name/number matching (folded, ranked), movie/series
LIKE search (escaped, prefix first), totals, min length, caching. No network."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db
from zapp.catalog import Catalog
from zapp.search import Search, fold


class FakeChannels:
    def __init__(self, chans, fail=False):
        self.data = {"channels": chans, "groups": []}
        self.fail = fail
        self.calls = 0

    async def get(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("down")
        return self.data


def ch(i, num, name, logo=None):
    return {"id": i, "number": num, "name": name, "logo_id": logo}


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, self.conn, None)
        self.s = Catalog(None, self.conn, None, kind="series")
        self.m.built_at = self.s.built_at = 1.0  # ready
        ins = "INSERT INTO {} (id, name, sname, year, poster, pop, fname) VALUES (?,?,?,?,?,?,?)"
        f = lambda rows: [r + (fold(r[1]),) for r in rows]  # noqa: E731  (fname, as the index build stores it)
        self.conn.executemany(ins.format("movies"), f([
            (1, "The Zorbo", "zorbo", 2001, 11, 50),
            (2, "Zorbo Returns", "zorbo returns", 2003, None, 40),
            (3, "Gozorbo", "gozorbo", 2003, None, 90),
            (4, "100% Pup", "100% pup", 2020, None, 5),
            (5, "1000 Pups", "1000 pups", 2021, None, 6),
            (6, "My_Movie", "my_movie", 2010, None, 1),
            (7, "MyXMovie", "myxmovie", 2010, None, 2),
            (8, "Amélie", "amélie", 2001, None, 7),
            (9, "Le Café", "le café", 2015, None, 8),
            (12, "Cafe Society", "cafe society", 2016, None, 3),
        ] + [(100 + i, f"Bulk Zorbo {i}", f"bulk zorbo {i}", 2000, None, None) for i in range(10)]))
        self.conn.executemany(ins.format("series"), f([
            (10, "Zorbo Show", "zorbo show", 2005, 21, 3),
            (11, "Other", "other", 2006, None, 4),
            (12, "Pokémon", "pokémon", 1997, None, 5),
        ]))
        self.conn.commit()
        self.chans = FakeChannels([
            ch(1, 1, "News One", 7), ch(2, 2, "Télé Ciné"), ch(3, 12, "Sports Max"), ch(4, 120, "Kids TV"),
            ch(5, 5.0, "Max Movies"), ch(6, 6.1, "Cinema Plus"), ch(7, None, "Maximum"),
        ])
        self.state = SimpleNamespace(catalog=self.m, series=self.s, channels=self.chans)
        self.se = Search(self.state)

    async def asyncTearDown(self):
        await self.m.close()
        await self.s.close()
        self.conn.close()
        self.tmp.cleanup()

    async def q(self, q):
        return json.loads((await self.se.body(q)).raw)


class Fold(unittest.TestCase):
    def test_fold(self):
        self.assertEqual(fold("Télé-Ciné  5!"), "tele cine 5")
        self.assertEqual(fold("ÉCOLE"), "ecole")
        self.assertEqual(fold("--"), "")

    def test_fold_accents_and_scripts(self):
        self.assertEqual(fold("Amélie"), "amelie")
        self.assertEqual(fold("CAFÉ"), fold("cafe"))
        self.assertEqual(fold("Straße Łódź Æon Øresund"), "strasse lodz aeon oresund")
        self.assertEqual(fold("ﬁlm Ｆｕｌｌ"), "film full")  # NFKD compat forms
        self.assertEqual(fold("My_Movié"), "my_movie")  # '_' kept on both paths
        # non-Latin text kept as is (marks not stripped, recomposed)
        for t in ("한국어", "हिन्दी", "東京", "москва й"):
            self.assertEqual(fold(t), t)
        self.assertEqual(fold("Москва"), "москва")


class Channels(Base):
    async def test_name_rank_prefix_first(self):
        d = await self.q("max")
        self.assertEqual([c["id"] for c in d["channels"]["items"]], [5, 7, 3])  # prefix (list order), then word
        self.assertEqual(d["channels"]["total"], 3)

    async def test_diacritic_and_case(self):
        d = await self.q("TELE cin")
        self.assertEqual([c["id"] for c in d["channels"]["items"]], [2])
        d = await self.q("ciné")
        self.assertEqual([c["id"] for c in d["channels"]["items"]], [6, 2])  # prefix before word start

    async def test_number(self):
        d = await self.q("12")
        self.assertEqual([c["id"] for c in d["channels"]["items"]], [3, 4])  # exact, then number prefix
        d = await self.q("6.1")
        self.assertEqual([c["id"] for c in d["channels"]["items"]], [6])
        self.assertEqual(d["channels"]["items"][0]["number"], "6.1")

    async def test_shape(self):
        d = await self.q("news")
        self.assertEqual(d["channels"]["items"], [{"id": 1, "number": "1", "name": "News One", "logo": "/api/logo/7"}])
        d = await self.q("max movies")
        self.assertEqual(d["channels"]["items"][0]["number"], "5")  # 5.0 shown as 5
        self.assertIsNone(d["channels"]["items"][0]["logo"])

    async def test_dispatcharr_down_uses_cache(self):
        self.chans.fail = True
        d = await self.q("kids")
        self.assertEqual([c["id"] for c in d["channels"]["items"]], [4])


class Vod(Base):
    async def test_movies_prefix_first_and_counts(self):
        d = await self.q("zorbo")
        items = d["movies"]["items"]
        self.assertEqual(d["movies"]["total"], 13)
        self.assertEqual(len(items), 8)  # top 8
        # name/sname prefix first (popularity order), then word start, then anywhere
        self.assertEqual([x["id"] for x in items[:2]], [1, 2])
        self.assertNotIn(3, [x["id"] for x in items])  # substring match ranks after 10 word-start ones
        self.assertEqual(items[0], {"kind": "movie", "id": 1, "name": "The Zorbo", "year": 2001,
                                    "poster": "/api/vod/poster/11"})
        self.assertEqual(d["series"]["total"], 1)
        self.assertEqual(d["series"]["items"][0]["id"], 10)
        self.assertEqual(d["series"]["items"][0]["kind"], "series")

    async def test_accent_insensitive(self):
        d = await self.q("amelie")
        self.assertEqual([x["id"] for x in d["movies"]["items"]], [8])
        d = await self.q("AMÉLIE")
        self.assertEqual([x["id"] for x in d["movies"]["items"]], [8])
        d = await self.q("cafe")
        self.assertEqual([x["id"] for x in d["movies"]["items"]], [12, 9])  # prefix, then word start
        d = await self.q("café")
        self.assertEqual(d["movies"]["total"], 2)
        d = await self.q("pokemon")
        self.assertEqual([x["id"] for x in d["series"]["items"]], [12])

    async def test_grid_list_accent_insensitive(self):
        b = json.loads(self.m.list(sort="name", q="AMELIE").raw)
        self.assertEqual([x["id"] for x in b["items"]], [8])
        b = json.loads(self.m.list(sort="name", q="Café").raw)
        self.assertEqual(sorted(x["id"] for x in b["items"]), [9, 12])
        b = json.loads(self.s.list(sort="name", q="pokémon").raw)
        self.assertEqual([x["id"] for x in b["items"]], [12])

    def test_fname_backfill(self):
        # rows from before 0.5 (fname NULL, user_version 0) get it from the baseline migration on the next start
        self.conn.execute("UPDATE movies SET fname = NULL")
        self.conn.execute("PRAGMA user_version = 0")
        self.conn.commit()
        db.migrate(self.conn)
        self.assertEqual(self.conn.execute("SELECT fname FROM movies WHERE id = 8").fetchone()[0], "amelie")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM movies WHERE fname IS NULL").fetchone()[0], 0)

    async def test_like_escaping(self):
        d = await self.q("100%")
        self.assertEqual([x["id"] for x in d["movies"]["items"]][:1], [4])  # as typed first; '%' no wildcard
        d = await self.q("my_m")
        self.assertEqual([x["id"] for x in d["movies"]["items"]], [6])

    async def test_not_ready(self):
        self.s.built_at = 0.0
        d = await self.q("zorbo")
        self.assertEqual(d["series"], {"total": 0, "items": []})
        self.assertFalse(d["ready"])


class Limits(Base):
    async def test_min_length(self):
        d = await self.q(" m ")
        self.assertEqual(d["channels"]["total"] + d["movies"]["total"] + d["series"]["total"], 0)
        self.assertEqual(self.chans.calls, 0)  # nothing asked for a too short query

    async def test_cap_and_whitespace(self):
        d = await self.q("  the   zorbo  ")
        self.assertEqual(d["q"], "the zorbo")
        d = await self.q("x" * 500)
        self.assertEqual(len(d["q"]), 100)

    async def test_cached_body(self):
        a = await self.se.body("zorbo")
        self.assertIs(a, await self.se.body("ZORBO"))
        self.m._bump(force=True)  # index changed: new answer
        self.assertIsNot(a, await self.se.body("zorbo"))


if __name__ == "__main__":
    unittest.main()
