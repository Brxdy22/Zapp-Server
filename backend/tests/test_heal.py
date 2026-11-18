import asyncio
import sqlite3
import unittest

from zapp.shows import Shows


class Heal(unittest.TestCase):
    def test_heal_moves_marks_by_season_episode(self):
        db = sqlite3.connect(":memory:")
        db.executescript("""
        CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE plays (id INTEGER PRIMARY KEY, kind TEXT, item TEXT, name TEXT, sid INTEGER);
        CREATE TABLE resume (profile_id INTEGER, kind TEXT, item INTEGER, sid INTEGER, name TEXT, pos REAL, dur REAL,
          updated REAL, PRIMARY KEY (profile_id, kind, item));
        CREATE TABLE watchlater (profile_id INTEGER, kind TEXT, id INTEGER, added REAL, PRIMARY KEY (profile_id, kind, id));
        CREATE TABLE liked (profile_id INTEGER, kind TEXT, id INTEGER, added REAL, PRIMARY KEY (profile_id, kind, id));
        CREATE TABLE vod_quality (kind TEXT, id INTEGER, flags TEXT, probed REAL);
        INSERT INTO series VALUES (9, 'Show X');
        INSERT INTO plays VALUES (1, 'episode', '100', 'Show X · S1 E2 · t', 5), (2, 'episode', '101', 'Show X · S1 E3 · t', 5);
        INSERT INTO resume VALUES (1, 'episode', 100, 5, NULL, 1, 1, 7), (1, 'episode', 999, 5, NULL, 1, 1, 7);
        INSERT INTO watchlater VALUES (1, 'series', 5, 1);
        """)
        sh = Shows(None, db, None, None)

        async def info(sid):
            return {"eps": [{"s": 1, "n": 2, "id": 200}, {"s": 1, "n": 3, "id": 201}]}
        sh._info = info
        self.assertEqual(asyncio.run(sh.heal(5)), 9)
        self.assertEqual(db.execute("SELECT item, sid FROM resume").fetchall(), [(200, 9)])
        self.assertEqual(db.execute("SELECT item, sid FROM plays ORDER BY id").fetchall(), [("200", 9), ("201", 9)])
        self.assertEqual(db.execute("SELECT id FROM watchlater").fetchall(), [(9,)])


if __name__ == "__main__":
    unittest.main()
