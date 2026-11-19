"""PRAGMA user_version migrations (db.migrate): fresh DB, old-shaped DBs, live-shaped DBs, order, rollback."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from zapp import catalog, db, settings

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


# The v1 (0.5-dev12 / dev13) shape of the tables that v2 (profiles) changes, plus the rest of v1.
V1 = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE favourites (channel_id INTEGER PRIMARY KEY, pos INTEGER);
CREATE TABLE cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL);
CREATE TABLE watchlater (kind TEXT, id INTEGER, added REAL, PRIMARY KEY (kind, id)) WITHOUT ROWID;
CREATE TABLE liked (kind TEXT, id INTEGER, added REAL, PRIMARY KEY (kind, id)) WITHOUT ROWID;
CREATE TABLE devices (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  hash TEXT NOT NULL UNIQUE, created REAL NOT NULL, last_seen REAL);
CREATE TABLE plays (id INTEGER PRIMARY KEY, kind TEXT, item TEXT, name TEXT, start REAL, stop REAL, secs REAL,
  sid INTEGER);
CREATE INDEX plays_start ON plays (start);
CREATE INDEX plays_kind_start ON plays (kind, start);
CREATE TABLE resume (kind TEXT, item INTEGER, sid INTEGER, name TEXT, pos REAL, dur REAL, updated REAL,
  PRIMARY KEY (kind, item)) WITHOUT ROWID;
CREATE INDEX resume_updated ON resume (updated);
CREATE TABLE aerio_progress (kind TEXT, item INTEGER, sid INTEGER, season INTEGER, ep INTEGER, pos REAL, dur REAL,
  updated REAL, done INTEGER, PRIMARY KEY (kind, item)) WITHOUT ROWID;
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

    def _dev12(self, version):
        """A 0.5-dev12 / dev13 DB (v1 shape: no profiles), user_version `version`, with some data."""
        c0 = sqlite3.connect(self.dir / "zapp.db")
        c0.executescript(V1)
        for s in (settings.SCHEMA, catalog.SCHEMA, catalog.SCHEMA_SERIES):
            c0.executescript(s)
        c0.execute("INSERT INTO favourites VALUES (5, 0), (2, 1)")
        c0.execute("INSERT INTO watchlater VALUES ('movie', 10, 5.0), ('series', 20, 6.0)")
        c0.execute("INSERT INTO liked VALUES ('movie', 11, 7.0)")
        c0.execute("INSERT INTO resume VALUES ('episode', 30, 20, 'S · S1E1', 100, 1000, 9.0), "
                   "('movie', 10, NULL, 'M', 50, 6000, 8.0)")
        c0.execute("INSERT INTO plays (kind, item, name, start, stop, secs) VALUES ('live', '5', 'x', 1, 2, 1)")
        c0.execute("INSERT INTO devices (name, hash, created) VALUES ('tv', 'h1', 1)")
        c0.execute("INSERT INTO settings VALUES ('maxTiles', '2')")
        c0.execute("INSERT INTO movies (id, name, sname, fname) VALUES (1, 'X', 'x', 'x')")
        c0.execute(f"PRAGMA user_version = {version}")
        c0.commit()
        c0.close()

    def test_live_shaped_db_without_version(self):
        # a 0.5-dev12 DB: every table and column already there, user_version still 0
        self._dev12(0)
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertEqual(c.execute("SELECT channel_id FROM favourites ORDER BY pos").fetchall(), [(5,), (2,)])
        self.assertEqual(c.execute("SELECT value FROM settings").fetchall(), [("2",)])

    def test_v2_profiles_from_v1(self):
        # a dev13 DB (user_version 1): every row lands in the Default profile (id 1), keys include profile_id
        self._dev12(1)
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertGreaterEqual(db.VERSION, 2)
        self.assertEqual(c.execute("SELECT id, name FROM profiles").fetchall(), [(1, "Default")])
        self.assertEqual(c.execute("SELECT profile_id, channel_id, pos FROM favourites ORDER BY pos").fetchall(),
                         [(1, 5, 0), (1, 2, 1)])
        self.assertEqual(c.execute("SELECT profile_id, kind, id, added FROM watchlater ORDER BY added").fetchall(),
                         [(1, "movie", 10, 5.0), (1, "series", 20, 6.0)])
        self.assertEqual(c.execute("SELECT profile_id, id FROM liked").fetchall(), [(1, 11)])
        self.assertEqual(c.execute("SELECT profile_id, kind, item, sid, name, pos FROM resume ORDER BY item").fetchall(),
                         [(1, "movie", 10, None, "M", 50.0), (1, "episode", 30, 20, "S · S1E1", 100.0)])
        self.assertEqual(c.execute("SELECT profile_id, secs FROM plays").fetchall(), [(1, 1.0)])
        self.assertEqual(c.execute("SELECT profile_id FROM devices").fetchall(), [(1,)])
        for t, pk in (("favourites", ["profile_id", "channel_id"]), ("watchlater", ["profile_id", "kind", "id"]),
                      ("liked", ["profile_id", "kind", "id"]), ("resume", ["profile_id", "kind", "item"])):
            got = [r[1] for r in sorted(c.execute(f"PRAGMA table_info({t})"), key=lambda r: r[5]) if r[5]]
            self.assertEqual(got, pk, t)
        idx = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertTrue({"resume_profile", "resume_updated", "plays_profile_start", "plays_start"} <= idx, idx)
        self.assertNotIn("favourites_v1", tables(c))
        # the same profile may now hold the same title as another one
        c.execute("INSERT INTO watchlater VALUES (2, 'movie', 10, 1.0)")
        c.execute("INSERT INTO favourites VALUES (2, 5, 0)")
        # plan uses the indexes (flat cost per profile)
        plan = " ".join(r[3] for r in c.execute(
            "EXPLAIN QUERY PLAN SELECT COUNT(*) FROM plays WHERE profile_id = 1 AND start >= 0"))
        self.assertIn("plays_profile_start", plan)
        plan = " ".join(r[3] for r in c.execute(
            "EXPLAIN QUERY PLAN SELECT kind FROM resume WHERE profile_id = 1 ORDER BY updated DESC LIMIT 10"))
        self.assertIn("resume_profile", plan)

    def test_v2_fresh_db_same_shape_as_migrated(self):
        self._dev12(1)
        m = self.open()
        other = Path(self.tmp.name) / "fresh"
        f = db.connect(other)
        self.conns.append(f)
        for t in ("favourites", "watchlater", "liked", "resume", "plays", "devices", "profiles"):
            self.assertEqual(cols(m, t), cols(f, t), t)
        self.assertEqual(f.execute("SELECT id, name FROM profiles").fetchall(), [(1, "Default")])

    def test_v3_login_drops_pin(self):
        # a dev30 DB (user_version 2) with the PIN lock on: PIN hash + cookie secret go, sessions table comes,
        # everything else stays
        self._dev12(1)
        c0 = self.open()
        self.conns.remove(c0)
        c0.execute("PRAGMA user_version = 2")
        c0.execute("DROP TABLE IF EXISTS sessions")
        c0.execute("INSERT INTO meta VALUES ('auth.pin', '{\"salt\": \"00\", \"hash\": \"11\"}'), "
                   "('auth.secret', 'ab'), ('dashboard.layout', '{}')")
        c0.commit()
        c0.close()
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertGreaterEqual(db.VERSION, 3)
        self.assertIn("sessions", tables(c))
        self.assertEqual(c.execute("SELECT key FROM meta WHERE key LIKE 'auth.%'").fetchall(), [])
        self.assertEqual(c.execute("SELECT value FROM meta WHERE key='dashboard.layout'").fetchone()[0], "{}")
        self.assertEqual(c.execute("SELECT channel_id FROM favourites ORDER BY pos").fetchall(), [(5,), (2,)])
        self.assertEqual(cols(c, "sessions"), {"id", "hash", "uid", "username", "level", "remember", "created",
                                               "last_seen", "agent"})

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

    # ---------- v6 discovery ----------
    def _v5(self):
        """A dev41/dev42 DB (user_version 5): movies/series/tmdb_text in their v5 shape, with data."""
        self._dev12(1)
        c0 = self.open()
        self.conns.remove(c0)
        c0.execute("DROP TABLE movies")
        c0.execute("DROP TABLE series")
        c0.executescript(V5_VOD)
        c0.execute("PRAGMA user_version = 5")
        c0.commit()
        c0.close()

    def test_v6_from_v5(self):
        self._v5()
        c = self.open()
        self.assertEqual(uv(c), db.VERSION)
        self.assertGreaterEqual(db.VERSION, 6)
        for t in ("movies", "series"):
            self.assertTrue({"q", "trend"} <= cols(c, t), t)
        self.assertIn("coll_id", cols(c, "tmdb_text"))
        self.assertTrue({"collections", "vod_quality", "history_hidden"} <= tables(c))
        self.assertEqual(c.execute("SELECT id, q, trend FROM movies ORDER BY id").fetchall(),
                         [(1, None, None), (2, "4K", None), (3, "4K", None)])
        self.assertEqual(c.execute("SELECT q FROM series").fetchall(), [(None,)])
        # untouched data
        self.assertEqual(c.execute("SELECT name, sname FROM movies WHERE id = 2").fetchone(), ("4K-NF - Dune", "dune"))
        self.assertEqual(c.execute("SELECT coll, coll_id FROM tmdb_text WHERE tmdb_id = 10").fetchone(), ("Saga", None))
        idx = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertTrue({"movies_q_added", "movies_trend", "series_q_added", "series_trend", "tmdb_text_coll"} <= idx)
        plan = " ".join(r[3] for r in c.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM movies WHERE q = '4K' ORDER BY added DESC LIMIT 20"))
        self.assertIn("movies_q_added", plan)
        plan = " ".join(r[3] for r in c.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM movies WHERE trend IS NOT NULL ORDER BY trend LIMIT 20"))
        self.assertIn("movies_trend", plan)
        plan = " ".join(r[3] for r in c.execute(
            "EXPLAIN QUERY PLAN SELECT tmdb_id FROM tmdb_text WHERE kind = 'movie' AND coll = 'Saga'"))
        self.assertIn("tmdb_text_coll", plan)

    def test_v6_idempotent(self):
        # run twice (e.g. a crash after the steps but before the version bump): same result, no error
        self._v5()
        c = self.open()
        before = c.execute("SELECT id, q FROM movies ORDER BY id").fetchall()
        db._m6_discovery(c)
        c.commit()
        self.assertEqual(c.execute("SELECT id, q FROM movies ORDER BY id").fetchall(), before)
        c.execute("PRAGMA user_version = 5")
        c.commit()
        self.assertEqual(db.migrate(c), db.VERSION)

    def test_v6_fresh_same_shape(self):
        self._v5()
        m = self.open()
        f = db.connect(Path(self.tmp.name) / "fresh")
        self.conns.append(f)
        from zapp import themes
        f.executescript(themes.SCHEMA)  # tmdb_text comes from themes.py at startup on a fresh DB
        for t in ("movies", "series", "collections", "vod_quality", "history_hidden"):
            self.assertEqual(cols(m, t), cols(f, t), t)
        self.assertEqual(cols(m, "tmdb_text"), cols(f, "tmdb_text"))

    def test_v6_rollback_dev42_code(self):
        # dev41/42 (5 migrations) on a v6 DB: left alone, and their writes (explicit column lists) still work
        self._v5()
        c = self.open()
        with self.assertLogs("zapp.db", "WARNING"):
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:5]), db.VERSION)
        c.executescript(catalog.SCHEMA)  # the dev42 Catalog init (CREATE IF NOT EXISTS)
        c.execute("INSERT INTO movies (id, uuid, name, sname, year, drating, tmdb_id, poster, added, dur, dgenres, "
                  "seen, fname) VALUES (2,'u','4K-NF - Dune','dune',2021,1,10,1,1,1,'',9,'dune') ON CONFLICT(id) "
                  "DO UPDATE SET name=excluded.name, seen=excluded.seen")
        c.execute("INSERT OR REPLACE INTO tmdb_text (kind, tmdb_id, ok, fetched, alt, keywords, people, coll, plot) "
                  "VALUES ('movie', 10, 1, 1, '', '', '[]', 'Saga', '')")
        c.commit()
        self.assertEqual(c.execute("SELECT q, seen FROM movies WHERE id = 2").fetchone(), ("4K", 9.0))
        self.assertEqual(uv(c), db.VERSION)



class V9DeviceApp(unittest.TestCase):
    """0.6-dev68: devices.app (TV app version) on a v8 DB; idempotent; dev67 code (v8) leaves it alone."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_v9_from_v8(self):
        c = sqlite3.connect(Path(self.tmp.name) / "zapp.db")
        c.execute("CREATE TABLE devices (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, hash TEXT NOT NULL "
                  "UNIQUE, created REAL NOT NULL, last_seen REAL, profile_id INTEGER NOT NULL DEFAULT 1)")  # dev67 shape
        self.assertEqual(db.migrate(c, db.MIGRATIONS[:8]), 8)  # a dev67 DB
        c.execute("INSERT INTO devices (name, hash, created, last_seen, profile_id) VALUES ('tv', 'h', 1, 2, 1)")
        c.commit()
        self.assertNotIn("app", db._cols(c, "devices"))
        self.assertEqual(db.migrate(c, db.MIGRATIONS[:9]), 9)
        self.assertEqual(c.execute("SELECT name, last_seen, profile_id, app FROM devices").fetchall(),
                         [("tv", 2.0, 1, None)])
        db._m9_device_app(c)  # again: no error
        self.assertEqual(db.migrate(c, db.MIGRATIONS[:8]), 9)  # dev67 code: left alone
        from zapp import devices
        c.execute("UPDATE devices SET app='0.5.0'")
        self.assertEqual(devices.Devices(c).meta[1]["app"], "0.5.0")
        f = db.connect(Path(self.tmp.name) / "fresh")  # fresh DB: same devices shape
        self.assertEqual(db._cols(c, "devices"), db._cols(f, "devices"))
        f.close()
        c.close()


# dev41/dev42 (v5) shape of movies, series, tmdb_text
V5_VOD = """
CREATE TABLE movies (id INTEGER PRIMARY KEY, uuid TEXT, name TEXT, sname TEXT, year INTEGER,
  drating REAL, rating REAL, tmdb_id INTEGER, poster INTEGER, added REAL,
  dur INTEGER, dgenres TEXT, genres TEXT, pop REAL, few INTEGER DEFAULT 0, seen REAL, fname TEXT);
CREATE INDEX movies_added ON movies (added);
CREATE TABLE series (id INTEGER PRIMARY KEY, uuid TEXT, name TEXT, sname TEXT, year INTEGER, ryear INTEGER,
  drating REAL, rating REAL, tmdb_id INTEGER, poster INTEGER, added REAL,
  eps INTEGER, dgenres TEXT, genres TEXT, pop REAL, few INTEGER DEFAULT 0, seen REAL, fname TEXT);
CREATE TABLE tmdb_text (kind TEXT NOT NULL, tmdb_id INTEGER NOT NULL, ok INTEGER, fetched REAL,
  alt TEXT, keywords TEXT, people TEXT, coll TEXT, plot TEXT, PRIMARY KEY (kind, tmdb_id)) WITHOUT ROWID;
INSERT INTO movies (id, name, sname, year, tmdb_id, added) VALUES (1, 'Arrival', 'arrival', 2016, 11, 1),
  (2, '4K-NF - Dune', 'dune', 2021, 10, 2), (3, 'Alien 4K', 'alien', 1979, 12, 3);
INSERT INTO series (id, name, sname, year) VALUES (1, 'Dark', 'dark', 2017);
INSERT INTO tmdb_text VALUES ('movie', 10, 1, 1, '', '', '[]', 'Saga', '');
"""


if __name__ == "__main__":
    unittest.main()
