"""0.6-dev41 name sort on the clean title: catalog._sname, migration v5 (_m5_clean_sname), index rebuild."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db
from zapp.catalog import Catalog, _sname

RAW = [  # id, raw name, year
    (1, "NF - The Tinkerers", 2023),
    (2, "4K-NF - Cinder (2024)", 2024),
    (3, "Aventine Drift", 2009),
    (4, "D+ - Some Film (2025) JANE ROE", 2025),
    (5, "EN - Pocketful (2025) (MULTI SUB)", 2025),
    (6, "Zephyrine 4K", 2007),
    (7, "AKRO - No Brake", 1996),  # real title: tag rule keeps it
    (8, "A Beetle's Year", 1998),
]
# by clean title, articles ignored: AKRO, Aventine Drift, Beetle's Year, Cinder, Pocketful, Some Film, Tinkerers, Zephyrine
ORDER = [7, 3, 8, 2, 5, 4, 1, 6]


def ids(b):
    return [i["id"] for i in json.loads(b.raw)["items"]]


class Key(unittest.TestCase):
    def test_clean_key(self):
        self.assertEqual(_sname("NF - The Tinkerers"), "tinkerers")
        self.assertEqual(_sname("4K-NF - Cinder (2024)", 2024), "cinder")
        self.assertEqual(_sname("Zephyrine 4K"), "zephyrine")
        self.assertEqual(_sname("The Lattice"), "lattice")  # old behaviour kept
        self.assertEqual(_sname("...And Mercy"), "and mercy")
        self.assertEqual(_sname(None), "")


class Migration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_v4_rows_backfilled_raw_kept(self):
        db.connect(self.dir).close()  # full schema
        c = sqlite3.connect(self.dir / "zapp.db")  # a dev40 (v4) index: raw-name sort keys
        for t in ("movies", "series"):
            c.executemany(f"INSERT INTO {t} (id, name, sname, fname, year) VALUES (?,?,?,?,?)",
                          [(i, n, n.lower(), n.lower(), y) for i, n, y in RAW])
        c.execute("PRAGMA user_version = 4")
        c.commit()
        c.close()
        c = db.connect(self.dir)
        try:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db.VERSION)
            for t in ("movies", "series"):
                got = [r[0] for r in c.execute(f"SELECT id FROM {t} ORDER BY sname, id")]
                self.assertEqual(got, ORDER)
                n, f = c.execute(f"SELECT name, fname FROM {t} WHERE id=1").fetchone()
                self.assertEqual((n, f), ("NF - The Tinkerers", "nf - the tinkerers"))  # raw names untouched
            plan = " ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN SELECT id FROM movies ORDER BY sname, id"))
            self.assertIn("movies_sname", plan)  # still served by the index
            db.migrate(c)  # idempotent: nothing pending
            c.execute("PRAGMA user_version = 4")
            c.commit()
            db.migrate(c)  # re-run of v5 itself: no change
            self.assertEqual([r[0] for r in c.execute("SELECT id FROM movies ORDER BY sname, id")], ORDER)
        finally:
            c.close()

    def test_large_index_fast(self):
        db.connect(self.dir).close()
        c = sqlite3.connect(self.dir / "zapp.db")
        c.executemany("INSERT INTO movies (id, name, sname, year) VALUES (?,?,?,?)",
                      [(i, f"NF - Title {i}", f"nf - title {i}", 2000) for i in range(1, 34001)])
        c.execute("PRAGMA user_version = 4")
        c.commit()
        c.close()
        t0 = time.perf_counter()
        c = db.connect(self.dir)
        took = time.perf_counter() - t0
        try:
            self.assertEqual(c.execute("SELECT sname FROM movies WHERE id=5").fetchone()[0], "title 5")
            self.assertLess(took, 10)
        finally:
            c.close()


class FakeDc:
    def __init__(self, rows):
        self.rows = rows

    async def get(self, path, params=None, **kw):
        if "categories" in path:
            body = []
        else:
            size, page = params.get("page_size", 100), params.get("page", 1)
            res = [{"id": i, "name": n, "year": y} for i, n, y in self.rows][(page - 1) * size:page * size]
            body = {"count": len(self.rows), "results": res}
        return SimpleNamespace(status_code=200, json=lambda: body)


class Rebuild(unittest.IsolatedAsyncioTestCase):
    async def test_rebuild_fills_clean_key_and_sorts(self):
        with tempfile.TemporaryDirectory() as d:
            conn = db.connect(Path(d))
            try:
                for kind in ("movie", "series"):
                    cat = Catalog(FakeDc(RAW), conn, SimpleNamespace(on=False), kind=kind)
                    await cat.close()  # no background loop: build by hand
                    await cat._build()
                    self.assertTrue(cat.ready)
                    t = cat.k.table
                    self.assertEqual(conn.execute(f"SELECT name, sname FROM {t} WHERE id=1").fetchone(),
                                     ("NF - The Tinkerers", "tinkerers"))
                    self.assertEqual(ids(cat.list(sort="name")), ORDER)
                    self.assertEqual(ids(cat.list(sort="name_desc")), ORDER[::-1])
                    # v6: the index build writes the quality column (same badge as the cards)
                    self.assertEqual(conn.execute(f"SELECT id FROM {t} WHERE q = '4K' ORDER BY id").fetchall(),
                                     [(2,), (6,)])
                    conn.execute(f"UPDATE {t} SET q = NULL")
                    await cat._build()  # rebuild rewrites it
                    self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {t} WHERE q = '4K'").fetchone()[0], 2)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()


class Accents(unittest.TestCase):
    """dev65: Latin accents ignored in the name sort ("Évrona" sorts with E, not after Z)."""

    def test_accent_key(self):
        self.assertEqual(_sname("Évrona"), "evrona")
        self.assertEqual(_sname("L'Été tranquille"), "l'ete tranquille")
        self.assertEqual(_sname("Æther Bloom"), "aether bloom")
        self.assertEqual(_sname("Übernacht"), "ubernacht")
        self.assertEqual(_sname("The Ånglemark"), "anglemark")  # article still dropped
        self.assertEqual(_sname("Борзик"), "борзик")  # other scripts kept

    def test_order(self):
        names = ["Zephyrine", "Évrona", "Ember", "Fennick", "Améline", "Aventine"]
        got = sorted(names, key=_sname)
        self.assertEqual(got, ["Améline", "Aventine", "Ember", "Évrona", "Fennick", "Zephyrine"])

    def test_group_names(self):
        from zapp.search import unaccent
        self.assertEqual(sorted(["Zee", "Émissions", "Enfants"], key=unaccent), ["Émissions", "Enfants", "Zee"])
