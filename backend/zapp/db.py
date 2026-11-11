"""SQLite via stdlib."""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS favourites (channel_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL);
CREATE TABLE IF NOT EXISTS watchlater (kind TEXT, id INTEGER, added REAL, PRIMARY KEY (kind, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS liked (kind TEXT, id INTEGER, added REAL, PRIMARY KEY (kind, id)) WITHOUT ROWID;
"""


def connect(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(data_dir / "zapp.db", check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    # 0.4: favourites keep their order (AerioTV sync is ordered); old rows sort by id
    if "pos" not in {r[1] for r in conn.execute("PRAGMA table_info(favourites)")}:
        conn.execute("ALTER TABLE favourites ADD COLUMN pos INTEGER")
        conn.execute("UPDATE favourites SET pos = channel_id")
        conn.commit()
    return conn
