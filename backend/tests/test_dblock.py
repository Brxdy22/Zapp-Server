"""0.6-dev71: the stuck-transaction lock. A write that fails "database is locked" and is swallowed without
rollback() left Python's implicit transaction open; the next SELECT pinned a stale snapshot in it and every
later write on the shared connection failed at once (SQLITE_BUSY_SNAPSHOT) until restart."""
import asyncio
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import httpx

from zapp import db, sync


def _poison(conn, path):
    """Reproduce the live state: a swallowed locked write, then a read inside the open transaction, then
    another connection writes."""
    other = sqlite3.connect(path, timeout=0.1)
    other.execute("INSERT INTO meta (key, value) VALUES ('x', '1')")  # other holds the write lock
    try:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('a', '1')")
    except sqlite3.OperationalError:
        pass  # swallowed, like devices._write_seen
    if isinstance(conn, db.Safe):  # Safe already cleaned up: force the old open-transaction state
        conn.execute("BEGIN")
    other.commit()
    conn.execute("SELECT count(*) FROM meta").fetchone()
    other.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('y', '2')")
    other.commit()
    other.close()


class StuckLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "zapp.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_plain_connection_stays_stuck(self):
        """The bug itself (stdlib behaviour): proves the mechanism."""
        conn = sqlite3.connect(self.path, timeout=0.1, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.commit()
        _poison(conn, self.path)
        for _ in range(3):
            t0 = time.monotonic()
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('b', '1')")
            self.assertLess(time.monotonic() - t0, 0.05)  # instant: the busy timeout never waits
        conn.close()

    def test_main_connection_heals(self):
        conn = db.connect(self.dir)
        conn.execute("PRAGMA busy_timeout = 100")
        _poison(conn, self.path)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('b', '1')")  # healed + retried
        conn.commit()
        self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='b'").fetchone()[0], "1")
        self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='y'").fetchone()[0], "2")
        conn.close()

    def test_swallowed_failure_leaves_nothing_open(self):
        conn = db.connect(self.dir)
        conn.execute("PRAGMA busy_timeout = 100")
        other = sqlite3.connect(self.path, timeout=0.1)
        other.execute("INSERT INTO meta (key, value) VALUES ('x', '1')")
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('a', '1')")
        self.assertFalse(conn.in_transaction)  # retry failed too: rolled back as well
        other.commit()
        other.close()
        conn.execute("SELECT 1").fetchone()
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('a', '1')")
        conn.commit()
        conn.close()

    def test_real_lock_wait_not_retried_but_cleaned(self):
        conn = db.connect(self.dir)
        conn.execute("PRAGMA busy_timeout = 600")
        other = sqlite3.connect(self.path, timeout=0.1)
        other.execute("INSERT INTO meta (key, value) VALUES ('x', '1')")
        t0 = time.monotonic()
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('a', '1')")
        self.assertLess(time.monotonic() - t0, 1.0)  # one wait only
        self.assertFalse(conn.in_transaction)  # nothing left open for the next caller
        other.commit()
        other.close()
        conn.execute("SELECT 1").fetchone()
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('a', '1')")
        conn.commit()
        conn.close()

    def test_busy_timeouts_set(self):
        conn = db.connect(self.dir)
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], db.BUSY_MS)
        self.assertEqual(conn.reader().execute("PRAGMA busy_timeout").fetchone()[0], db.STATS_BUSY_MS)
        conn.close()

    def test_tend_ends_left_open_transaction(self):
        conn = db.connect(self.dir)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('t', '1')")  # never committed
        self.assertFalse(db.tend(conn))  # first sighting
        self.assertTrue(db.tend(conn))  # still open: committed
        self.assertFalse(conn.in_transaction)
        c2 = sqlite3.connect(self.path)
        self.assertEqual(c2.execute("SELECT value FROM meta WHERE key='t'").fetchone()[0], "1")
        c2.close()
        self.assertFalse(db.tend(conn))
        conn.close()

    def test_checkpoint(self):
        conn = db.connect(self.dir)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('c', '1')")
        conn.commit()
        busy, frames, done = db.checkpoint(self.path)
        self.assertEqual(busy, 0)
        self.assertEqual(frames, done)
        conn.close()

    def test_upkeep_runs_and_skips_busy_lock(self):
        conn = db.connect(self.dir)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('u', '1')")

        async def go():
            import threading
            held = threading.Lock()
            held.acquire()
            t = asyncio.create_task(db.upkeep([(conn, None), (conn, held)], self.path, every=0.01))
            await asyncio.sleep(0.1)
            t.cancel()
            held.release()

        asyncio.run(go())
        self.assertFalse(conn.in_transaction)
        conn.close()


class SyncError(unittest.TestCase):
    def test_reason_keeps_sqlite_message(self):
        self.assertEqual(sync._why(sqlite3.OperationalError("database is locked")),
                         "OperationalError: database is locked")
        self.assertEqual(sync._why(httpx.ConnectError("x")), "Dispatcharr unreachable")
        self.assertEqual(sync._why(ValueError("secret-ish http://h/?token=1")), "ValueError")


if __name__ == "__main__":
    unittest.main()
