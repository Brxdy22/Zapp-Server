"""PRAGMA user_version migrations (db.migrate): fresh DB, old-shaped DBs, live-shaped DBs, order, rollback."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from zapp import catalog, db, devices, playback, settings, stats

# A 0.3-era DB: favourites without pos, plays without sid, movies without fname, no settings/devices/resume.
OLD = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE favourites (channel_id INTEGER PRIMARY KEY);
CREATE TABLE cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL);
CREATE TABLE plays (id INTEGER PRIMARY KEY, kind TEXT, item TEXT, name TEXT, start REAL, stop REAL, secs REAL);
CREATE TABLE movies (id INTEGER PRIMARY KEY, uuid TEXT, name TEXT, sname TEXT, year INTEGER, poster INTEGER,
  drating REAL, rating REAL, votes INTEGER, tmdb_id INTEGER, added REAL, dur INTEGER, dgenres TEXT, genres TEXT,
  pop REAL, few INTEGER DEFAULT 0, seen REAL);
INSERT INTO meta VALUES ('catalog_built', '123.0');
INSERT INTO favourites VALUES (7), (3);
INSERT INTO plays (kind, item, name, start, stop, secs) VALUES ('live', '7', 'News', 1, 100, 99);
INSERT INTO movies (id, name, sname) VALUES (8, 'Amélie', 'amelie');
"""


def tables(conn) -> set:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def cols(conn, t) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}


def uv(conn) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


class Migrations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.conns = []

    def tearDown(self):
        for c in self.conns:
            c.close()
        self.tmp.cleanup()

    def open(self):
        c = db.connect(self.dir)
        self.conns.append(c)
        return c

    def raw(self, script):
        c = sqlite3.connect(self.dir / "zapp.db")
        c.executescript(script)
        c.commit()
        c.close()

    def test_fresh_db_gets_baseline(self):
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertGreaterEqual(db.VERSION, 1)
        want = {"meta", "favourites", "cache", "watchlater", "liked", "settings", "devices", "plays", "resume",
                "aerio_progress", "movies", "series", "categories", "series_categories", "tmdb_meta"}
        self.assertTrue(want <= tables(c), want - tables(c))
        self.assertIn("pos", cols(c, "favourites"))
        self.assertIn("fname", cols(c, "series"))

    def test_old_db_upgrades_and_keeps_data(self):
        self.raw(OLD)
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertEqual(c.execute("SELECT channel_id, pos FROM favourites ORDER BY channel_id").fetchall(),
                         [(3, 3), (7, 7)])  # old rows keep id order
        self.assertIn("sid", cols(c, "plays"))
        self.assertEqual(c.execute("SELECT secs FROM plays").fetchall(), [(99.0,)])
        self.assertEqual(c.execute("SELECT fname FROM movies WHERE id = 8").fetchone()[0], "amelie")
        self.assertEqual(c.execute("SELECT value FROM meta WHERE key='catalog_built'").fetchone()[0], "123.0")
        self.assertIn("settings", tables(c))

    def test_live_shaped_db_without_version(self):
        # a 0.5-dev12 DB: every table and column already there, user_version still 0
        c0 = sqlite3.connect(self.dir / "zapp.db")
        for s in (db.SCHEMA, settings.SCHEMA, devices.SCHEMA, stats.SCHEMA, playback.RESUME_SCHEMA,
                  catalog.SCHEMA, catalog.SCHEMA_SERIES):
            c0.executescript(s)
        c0.execute("ALTER TABLE favourites ADD COLUMN pos INTEGER")
        c0.execute("INSERT INTO favourites VALUES (5, 0), (2, 1)")
        c0.execute("INSERT INTO settings VALUES ('maxTiles', '2')")
        c0.execute("INSERT INTO movies (id, name, sname, fname) VALUES (1, 'X', 'x', 'x')")
        c0.commit()
        self.assertEqual(uv(c0), 0)
        c0.close()
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertEqual(c.execute("SELECT channel_id FROM favourites ORDER BY pos").fetchall(), [(5,), (2,)])
        self.assertEqual(c.execute("SELECT value FROM settings").fetchall(), [("2",)])

    def test_idempotent_restart(self):
        self.raw(OLD)
        self.open().close()
        self.conns.clear()
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM favourites").fetchone()[0], 2)
        db.migrate(c)  # nothing pending: no-op
        self.assertEqual(uv(c), db.VERSION)

    def test_ordered_only_pending_run(self):
        c = self.open()
        ran = []

        def m2(conn):
            ran.append(2)
            conn.execute("CREATE TABLE extra (x INTEGER)")

        def m3(conn):
            ran.append(3)
            conn.execute("ALTER TABLE extra ADD COLUMN y TEXT")

        self.assertEqual(db.migrate(c, db.MIGRATIONS + [m2, m3]), db.VERSION + 2)
        self.assertEqual(ran, [2, 3])
        self.assertEqual(cols(c, "extra"), {"x", "y"})
        self.assertEqual(db.migrate(c, db.MIGRATIONS + [m2, m3]), db.VERSION + 2)
        self.assertEqual(ran, [2, 3])  # nothing re-run

    def test_failed_migration_rolls_back(self):
        c = self.open()

        def bad(conn):
            conn.execute("CREATE TABLE half (x INTEGER)")
            conn.execute("INSERT INTO favourites (channel_id, pos) VALUES (99, 0)")
            raise RuntimeError("boom")

        with self.assertLogs("zapp.db", "ERROR"), self.assertRaises(RuntimeError):
            db.migrate(c, db.MIGRATIONS + [bad])
        self.assertEqual(uv(c), db.VERSION)
        self.assertNotIn("half", tables(c))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM favourites").fetchone()[0], 0)

    def test_newer_db_left_alone(self):
        c = self.open()
        c.execute(f"PRAGMA user_version = {db.VERSION + 5}")
        c.commit()
        with self.assertLogs("zapp.db", "WARNING"):
            self.assertEqual(db.migrate(c), db.VERSION + 5)
        self.assertEqual(uv(c), db.VERSION + 5)


if __name__ == "__main__":
    unittest.main()
