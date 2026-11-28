"""dev108 P4 backend performance: catalog build off the event loop, synchronous=NORMAL on every connection,
large Dispatcharr JSON parsed off the loop, live playlist compose memo, guide blob write in a thread."""
import asyncio
import json
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db as dbm
from zapp import dispatcharr as D
from zapp import live as L
from zapp.catalog import Catalog

N = 1500
GEN = ["Action", "Drama", "Comedy, Thriller"]


class FakeDc:
    """Paged VOD list (two categories + titles in none) with JSON bodies."""

    def __init__(self, n=N):
        self.n = n

    async def get(self, path, params=None, **kw):
        params = params or {}
        if "categories" in path:
            body = [{"id": 1, "name": "Alpha", "category_type": params.get("category_type")},
                    {"id": 2, "name": "Beta", "category_type": params.get("category_type")}]
        else:
            ids = list(range(1, self.n + 1))
            cat = params.get("category")
            if cat:
                ids = [i for i in ids if i % 3 == (1 if cat.startswith("Alpha") else 2)]
            size, page = params.get("page_size", 100), params.get("page", 1)
            res = [{"id": i, "name": f"Title {i} 4K" if i % 7 == 0 else f"Title {i}", "year": 1990 + i % 30,
                    "tmdb_id": i, "genre": GEN[i % 3], "rating": "6.5", "created_at": "2024-01-01T00:00:00Z",
                    "episode_count": i % 9} for i in ids[(page - 1) * size:page * size]]
            body = {"count": len(ids), "results": res}
        raw = json.dumps(body).encode()
        return SimpleNamespace(status_code=200, content=raw, json=lambda: json.loads(raw))


def dump(conn, cat):
    k = cat.k
    cols = f"id, name, sname, fname, q, year, genres, rating, few, pop, {k.extra}" + (", ryear" if k.ryear else "")
    return (conn.execute(f"SELECT {cols} FROM {k.table} ORDER BY id").fetchall(),
            conn.execute(f"SELECT id, name, enabled, ord FROM {k.cats} ORDER BY id").fetchall(),
            conn.execute(f"SELECT cat, {k.col} FROM {k.link} ORDER BY 1, 2").fetchall())


def meta(conn, kind):
    t = "tmdb_meta" if kind == "movie" else "tmdb_tv_meta"
    extra = ", last" if kind == "series" else ""
    vals = ", 2001" if kind == "series" else ""
    conn.executemany(f"INSERT OR REPLACE INTO {t} (tmdb_id, genres, pop, vote, votes, ok, fetched{extra}) "
                     f"VALUES (?, 'Drama', ?, 7.5, ?, 1, 0{vals})", [(i, i / 10, i % 50) for i in range(1, N, 2)])
    conn.commit()


class CatalogBuild(unittest.IsolatedAsyncioTestCase):
    async def _built(self, conn, kind):
        cat = Catalog(FakeDc(), conn, SimpleNamespace(on=False), kind=kind)
        await cat.close()
        meta(conn, kind)
        await cat._build()
        return cat

    async def test_same_rows_as_inline_and_off_loop(self):
        for kind in ("movie", "series"):
            with tempfile.TemporaryDirectory() as d:
                plain = sqlite3.connect(":memory:", check_same_thread=False)  # no _path: inline, as before
                dbm.migrate(plain)
                conn = dbm.connect(Path(d))
                try:
                    a = await self._built(plain, kind)
                    b = await self._built(conn, kind)
                    self.assertTrue(a.ready and b.ready)
                    self.assertEqual(len(dump(conn, b)[0]), N)
                    self.assertEqual(dump(plain, a), dump(conn, b))
                    for sort in ("year", "name", "rating"):
                        self.assertEqual(a.list(sort=sort).raw, b.list(sort=sort).raw)
                finally:
                    plain.close()
                    conn.close()

    async def test_writes_off_loop_and_loop_keeps_running(self):
        with tempfile.TemporaryDirectory() as d:
            conn = dbm.connect(Path(d))
            try:
                cat = Catalog(FakeDc(6000), conn, SimpleNamespace(on=False), kind="movie")
                await cat.close()
                main = threading.get_ident()
                where = []
                orig = cat._finish

                def finish(*a):
                    where.append(threading.get_ident())
                    time.sleep(0.3)  # a slow final UPDATE: the loop must not wait for it
                    return orig(*a)

                cat._finish = finish
                ticks, stop = [], asyncio.Event()

                async def ticker():
                    while not stop.is_set():
                        t = time.perf_counter()
                        await asyncio.sleep(0.01)
                        ticks.append(time.perf_counter() - t)

                tt = asyncio.create_task(ticker())
                await cat._build()
                stop.set()
                await tt
                self.assertTrue(cat.ready)
                self.assertEqual(len(where), 1)
                self.assertNotEqual(where[0], main)
                self.assertLess(max(ticks), 0.25)  # the 0.3 s finish ran while the loop ticked on
                # readers see the committed result (shared write connection + read pool)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0], 6000)
                self.assertEqual(dbm.reader(conn).execute("SELECT COUNT(*) FROM movies").fetchone()[0], 6000)
            finally:
                conn.close()

    async def test_open_write_on_shared_connection_does_not_block_build(self):
        with tempfile.TemporaryDirectory() as d:
            conn = dbm.connect(Path(d))
            try:
                cat = await self._built(conn, "movie")
                conn.execute("UPDATE movies SET q = NULL")  # left open (no commit)
                t0 = time.perf_counter()
                await cat._build()
                self.assertLess(time.perf_counter() - t0, 5)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM movies WHERE q = '4K'").fetchone()[0], N // 7)
            finally:
                conn.close()

    async def test_run_keeps_counts_not_pages(self):
        import inspect
        from zapp import catalog
        src = inspect.getsource(catalog.Catalog._build)
        self.assertNotIn("out += ds", src)


class Synchronous(unittest.TestCase):
    def test_every_connection_normal(self):
        with tempfile.TemporaryDirectory() as d:
            conn = dbm.connect(Path(d))
            try:
                self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 1)
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                got = []
                t = threading.Thread(target=lambda: got.append(
                    dbm.reader(conn).execute("PRAGMA synchronous").fetchone()[0]))
                t.start()
                t.join()
                self.assertEqual(got, [1])
                from zapp.trend import Trend
                from zapp.themes import Themes
                for cls in (Trend, Themes):
                    w, own = (lambda r: r if isinstance(r, tuple) else (r, True))(cls._writer(SimpleNamespace(db=conn)))
                    self.assertTrue(own)
                    self.assertEqual(w.execute("PRAGMA synchronous").fetchone()[0], 1)
                    w.close()
                cat = SimpleNamespace(db=conn)
                w = Catalog._writer(cat)
                self.assertEqual(w.execute("PRAGMA synchronous").fetchone()[0], 1)
                w.close()
                from zapp.stats import Stats
                async def stats_sync():
                    st = Stats(SimpleNamespace(), Path(d), Path(d))
                    for t in (getattr(st, "sampler", None),):
                        if t:
                            t.cancel()
                    v = st.conn.execute("PRAGMA synchronous").fetchone()[0]
                    st.conn.close()
                    return v

                self.assertEqual(asyncio.run(stats_sync()), 1)
            finally:
                conn.close()

    def test_no_bare_connect_in_app(self):
        """Every app connection goes through db.open_file (so it gets synchronous=NORMAL)."""
        root = Path(dbm.__file__).parent
        bad = []
        for p in sorted(root.glob("*.py")):
            for i, ln in enumerate(p.read_text().splitlines(), 1):
                if re.search(r"\bsqlite3\.connect\(", ln) and not ln.lstrip().startswith(('"', "#")) and not (p.name == "db.py" and "c = sqlite3.connect(path, **kw)" in ln):
                    bad.append(f"{p.name}:{i}")
        self.assertEqual(bad, [])


class Json(unittest.IsolatedAsyncioTestCase):
    def _r(self, size, where):
        raw = json.dumps({"x": "a" * size}).encode()

        def parse():
            where.append(threading.get_ident())
            return json.loads(raw)

        return SimpleNamespace(content=raw, json=parse, status_code=200, raise_for_status=lambda: None)

    async def test_threshold(self):
        main = threading.get_ident()
        where = []
        self.assertEqual(len((await D.ajson(self._r(100, where)))["x"]), 100)
        self.assertEqual(where, [main])  # small: inline
        where.clear()
        await D.ajson(self._r(D.JSON_THREAD + 10, where))
        self.assertNotEqual(where[0], main)  # big: worker thread
        where.clear()
        await D.ajson(SimpleNamespace(json=lambda: where.append(threading.get_ident()) or {}))  # no content attr
        self.assertEqual(where, [main])

    async def test_get_json_uses_it(self):
        main = threading.get_ident()
        where = []
        c = D.Dispatcharr.__new__(D.Dispatcharr)
        r = self._r(D.JSON_THREAD * 2, where)

        async def get(path, **kw):
            return r

        c.get = get
        d = await c.get_json("/api/channels/channels/")
        self.assertEqual(len(d["x"]), D.JSON_THREAD * 2)
        self.assertNotEqual(where[0], main)


def plist(first, n, disc_at=None):
    out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{first}"]
    for s in range(first, first + n):
        if s == disc_at:
            out.append("#EXT-X-DISCONTINUITY")
        out += ["#EXTINF:2.000000,", f"seg/{s}.ts"]
    return "\n".join(out) + "\n"


class ComposeMemo(unittest.TestCase):
    def job(self):
        return SimpleNamespace(past=[], discs=[10], head=[], min_seq=None, pl_memo=None)

    def check(self, job, text, keep=5):
        got = L.composed(job, text, keep)
        self.assertEqual(got, L._compose(text, keep, job.discs, job.past, job.head, job.min_seq).encode())
        return got

    def test_hit_miss_invalidate(self):
        j = self.job()
        t = plist(10, 8)
        a = self.check(j, t)
        self.assertIs(L.composed(j, "".join(t), 5), a)  # same text by value (a fresh read): hit
        b = self.check(j, plist(10, 9))  # a new segment landed
        self.assertIsNot(b, a)
        self.assertIn(b"seg/18.ts", b)
        self.assertNotEqual(self.check(j, plist(10, 9), keep=6), b)  # other window: other answer
        j.discs.append(16)  # a new run started (discontinuity)
        c = self.check(j, plist(10, 9))
        self.assertIn(b"#EXT-X-DISCONTINUITY\n", c)
        j.min_seq = 15  # prune moved the oldest segment
        d = self.check(j, plist(10, 9))
        self.assertNotIn(b"seg/14.ts", d)
        # earlier runs' segments: appended / dropped at the head
        j.min_seq = None
        j.past = [(s, ["#EXTINF:2.000000,", f"seg/{s}.ts"]) for s in range(1, 9)]
        e = self.check(j, plist(10, 9), keep=20)
        j.past.append((9, ["#EXTINF:2.000000,", "seg/9.ts"]))
        self.assertIn(b"seg/9.ts", self.check(j, plist(10, 9), keep=20))
        del j.past[:2]
        self.assertNotEqual(self.check(j, plist(10, 9), keep=20), e)
        j.head = ["#EXTM3U", "#EXT-X-MEDIA-SEQUENCE:1"]
        self.check(j, "")  # between two runs: header from the last run

    def test_playlist_uses_memo(self):
        import inspect
        self.assertIn("composed(job, text)", inspect.getsource(L.Live.playlist))
        self.assertTrue(hasattr(L.Remux(SimpleNamespace(http=SimpleNamespace(headers={})), "u", Path(tempfile.gettempdir())), "pl_memo"))


class GuideBlob(unittest.IsolatedAsyncioTestCase):
    async def test_blob_written_in_thread(self):
        from zapp import guide as G
        with tempfile.TemporaryDirectory() as d:
            conn = dbm.connect(Path(d))
            try:
                g = G.Guide(None, None, conn)
                data = {"1": [{"t": "x" * 100}]}

                async def fetch():
                    g._next_span = ("a", "b")
                    return data

                g._fetch = fetch
                main = threading.get_ident()
                where = []
                orig = dbm._write_file

                def wf(*a):
                    where.append(threading.get_ident())
                    return orig(*a)

                dbm._write_file = wf
                try:
                    await g._refresh()
                finally:
                    dbm._write_file = orig
                self.assertEqual(len(where), 1)
                self.assertNotEqual(where[0], main)
                self.assertFalse(conn.in_transaction)
                row = conn.execute("SELECT value FROM cache WHERE key = ?", (G.KEY,)).fetchone()
                self.assertEqual(json.loads(row[0]), data)
                self.assertIs(g.data, data)
            finally:
                conn.close()

    def test_channel_blob_off_loop(self):
        import inspect
        from zapp import channels
        src = inspect.getsource(channels.Channels._refresh)
        self.assertIn("dbm.write_off(self.conn", src)
        self.assertIn("to_thread(json.dumps", src)

    async def test_plain_connection_inline(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL)")
        await dbm.write_off(conn, "INSERT INTO cache VALUES (?, ?, ?)", ("k", "v", 1.0))
        self.assertFalse(conn.in_transaction)
        self.assertEqual(conn.execute("SELECT value FROM cache").fetchone()[0], "v")


if __name__ == "__main__":
    unittest.main()
