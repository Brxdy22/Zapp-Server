"""Kid VOD age cap: US rating parsing + ranks, the vod_cert store (seed from cache, note, coverage, backfill
order + daily budget), allowed sets, the grid list cap in SQL (zero change without a cap), the kidvod card
filter + title id checks, and the backfill against a fake TMDB. No network."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import certs, db, kidvod
from zapp.catalog import Catalog
from zapp.certs import Certs, cap_rank, movie_cert, rank, tv_cert


def ids(b):
    return [i["id"] for i in json.loads(b.raw)["items"]]


class Parse(unittest.TestCase):
    def test_movie_cert(self):
        d = {"results": [{"iso_3166_1": "DE", "release_dates": [{"certification": "12", "type": 3}]},
                         {"iso_3166_1": "US", "release_dates": [{"certification": "", "type": 1},
                                                               {"certification": "PG-13", "type": 4},
                                                               {"certification": "PG", "type": 3}]}]}
        self.assertEqual(movie_cert(d), "PG")  # theatrical first
        self.assertEqual(movie_cert({"results": [{"iso_3166_1": "US", "release_dates": [{"certification": "R", "type": 5}]}]}), "R")
        self.assertEqual(movie_cert({"results": [{"iso_3166_1": "GB", "release_dates": [{"certification": "U"}]}]}), "")
        self.assertEqual(movie_cert(None), "")

    def test_tv_cert(self):
        self.assertEqual(tv_cert({"results": [{"iso_3166_1": "CA", "rating": "G"}, {"iso_3166_1": "US", "rating": "TV-Y7"}]}), "TV-Y7")
        self.assertEqual(tv_cert({"results": []}), "")

    def test_ranks(self):
        self.assertEqual([rank("movie", c) for c in ("G", "PG", "pg-13", "R", "NC-17", "NR", "", None)], [1, 2, 3, 4, 5, 0, 0, 0])
        self.assertEqual([rank("series", c) for c in ("TV-Y", "TV-Y7", "TV-G", "TV-PG", "TV-14", "TV-MA", "PG")],
                         [1, 2, 3, 4, 5, 6, 0])
        self.assertEqual((cap_rank("movie", "PG"), cap_rank("series", None)), (2, 0))


class Store(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, c, None)
        self.s = Catalog(None, c, None, kind="series")
        self.m.built_at = self.s.built_at = 1.0
        c.executemany("INSERT INTO movies (id, name, sname, fname, year, tmdb_id, genres, pop) VALUES (?,?,?,?,?,?,?,?)",
                      [(1, "Toons", "toons", "toons", 2001, 501, "|Animation|Family|", 5),
                       (2, "Drama", "drama", "drama", 2002, 502, "|Drama|", 90),
                       (3, "Teen", "teen", "teen", 2003, 503, "|Comedy|", 50),
                       (4, "NoRating", "norating", "norating", 2004, 504, "|Family|", 1),
                       (5, "NoTmdb", "notmdb", "notmdb", 2005, None, "", 0),
                       (6, "Toons HD", "toons hd", "toons hd", 2001, 501, "|Animation|Family|", 5)])
        c.executemany("INSERT INTO series (id, name, sname, fname, year, tmdb_id, genres, pop) VALUES (?,?,?,?,?,?,?,?)",
                      [(8, "Cubs", "cubs", "cubs", 2001, 801, "|Kids|", 3), (9, "Crime", "crime", "crime", 2002, 802, "|Crime|", 9)])
        c.execute("INSERT INTO cache (key, value, fetched) VALUES ('tmdb:movie:502', ?, 1)", (json.dumps({"cert": "R", "pop": 1}),))
        c.execute("INSERT INTO cache (key, value, fetched) VALUES ('tmdb:tv:801', ?, 1)", (json.dumps({"cert": "TV-Y"}),))
        c.commit()
        self.ce = Certs(c, None, {"movie": self.m, "series": self.s})

    async def asyncTearDown(self):
        await self.m.close()
        await self.s.close()
        self.conn.close()
        self.tmp.cleanup()

    async def test_migration_v7_and_seed(self):
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone()[0], db.VERSION)
        self.assertGreaterEqual(db.VERSION, 7)
        self.assertEqual(self.ce.seed(), 2)
        self.assertEqual(self.ce.seed(), 0)  # kept rows stay
        cov = self.ce.coverage()
        self.assertEqual(cov["movie"], {"titles": 4, "rated": 1, "unrated": 0, "todo": 3})
        self.assertEqual(cov["series"]["rated"], 1)

    async def test_allowed_and_list_cap(self):
        self.ce.note_many([("movie", 501, "G"), ("movie", 502, "R"), ("movie", 503, "PG-13"), ("movie", 504, "")])
        g0 = self.ce.gen
        self.ce.note("movie", 501, "G")  # unchanged: no write, no gen bump
        self.assertEqual(self.ce.gen, g0)
        self.assertEqual(self.ce.allowed("movie", 2), {1, 6})
        self.assertEqual(self.ce.allowed("movie", 3), {1, 3, 6})
        self.assertEqual(await self.ce.aallowed("movie", 4), {1, 2, 3, 6})  # unrated 4 + no tmdb 5 never
        self.assertEqual(self.ce.allowed("movie", 0), frozenset())
        full = ids(self.m.list(sort="year"))
        self.assertEqual(sorted(full), [1, 2, 3, 4, 5, 6])  # no cap: unchanged
        self.assertEqual(sorted(ids(self.m.list(sort="year", cap=2, capgen=self.ce.gen))), [1, 6])
        self.assertEqual(sorted(ids(self.m.list(sort="popular", cap=3, capgen=self.ce.gen))), [1, 3, 6])
        self.assertTrue(set(ids(self.m.list(sort="trending", cap=2, capgen=self.ce.gen))) <= {1, 6})
        self.ce.note("movie", 503, "PG")  # new rating: new generation, new list key
        self.assertEqual(sorted(ids(self.m.list(sort="year", cap=2, capgen=self.ce.gen))), [1, 3, 6])

    async def test_todo_order_and_budget(self):
        self.assertEqual(self.ce._todo("movie", 10), [501, 504, 502, 503])  # kid genres first, then popular
        self.assertEqual(self.ce._todo("series", 10), [801, 802])
        self.assertEqual(self.ce._budget(), certs.CERT_DAY)
        self.assertEqual(self.ce._budget(40), certs.CERT_DAY - 40)
        self.assertEqual(Certs(self.conn)._budget(), certs.CERT_DAY - 40)  # stored per day

    async def test_backfill_fake_tmdb(self):
        calls = []

        class Api:
            async def get(self, path):
                calls.append(path)
                tid = int(path.split("/")[2])
                if tid == 503:
                    return SimpleNamespace(status_code=404, headers={}, json=lambda: {})
                if path.startswith("/tv/"):
                    return SimpleNamespace(status_code=200, headers={}, json=lambda: {"results": [{"iso_3166_1": "US", "rating": "TV-G"}]})
                return SimpleNamespace(status_code=200, headers={},
                                       json=lambda: {"results": [{"iso_3166_1": "US", "release_dates": [{"certification": "PG", "type": 3}]}]})

        async def slot(rate):
            return None

        tm = SimpleNamespace(on=True, api=Api(), slot=slot, backoff=lambda w: None)
        ce = Certs(self.conn, tm, {"movie": self.m, "series": self.s})
        ce.wake()
        await ce.task
        self.assertEqual(len(calls), 6)  # 4 movies + 2 series, one call each
        self.assertTrue(all(p.endswith(("/release_dates", "/content_ratings")) for p in calls))
        cov = ce.coverage()
        self.assertEqual((cov["movie"]["rated"], cov["movie"]["unrated"], cov["movie"]["todo"]), (3, 1, 0))
        self.assertEqual(ce._budget(), certs.CERT_DAY - 6)
        ce.woke = 0
        ce.wake()
        await ce.task
        self.assertEqual(len(calls), 6)  # nothing left: no more calls


class Filter(unittest.TestCase):
    def test_cut_cards_anywhere(self):
        ok = kidvod.judge({1}, {8}, {70: {"sid": 8}, 71: {"sid": 9}})
        o = {"rows": [{"key": "x", "items": [{"kind": "movie", "id": 1}, {"kind": "movie", "id": 2},
                                              {"kind": "series", "id": 9}, {"kind": "episode", "id": 70},
                                              {"kind": "episode", "id": 71}, {"kind": "episode", "id": 72, "sid": 8},
                                              {"kind": "episode", "id": 73}, {"kind": "live", "id": 5},
                                              {"kind": "collection", "id": "c1"}, {"name": "tile", "kind": "movie"}]}],
             "n": 3}
        got = kidvod.cut(o, ok)["rows"][0]["items"]
        self.assertEqual([(x.get("kind"), x.get("id")) for x in got],
                         [("movie", 1), ("episode", 70), ("episode", 72), ("live", 5), ("collection", "c1"), ("movie", None)])

    def test_person_cut(self):
        o = {"items": [{"id": 1}, {"id": 2}], "series": [{"id": 8}, {"id": 9}], "name": "X"}
        self.assertEqual(kidvod.person_cut(o, {1}, {9}), {"items": [{"id": 1}], "series": [{"id": 9}], "name": "X"})


class Handle(unittest.IsolatedAsyncioTestCase):
    """kidvod.handle with a fake inner app: id checks and the body filter."""

    def state(self):
        kd = SimpleNamespace(ranks={2: (2, 2)})
        ce = SimpleNamespace(gen=1, wake=lambda: None)

        async def aallowed(kind, cap):
            return frozenset({1}) if kind == "movie" else frozenset({8})

        ce.aallowed = aallowed
        shows = SimpleNamespace(eps={70: {"sid": 8}, 71: {"sid": 9}})

        async def episode(eid):
            return None

        shows.episode = episode
        return SimpleNamespace(kids=kd, certs=ce, shows=shows)

    async def call(self, path, body=None, headers=()):
        seen = {}
        out = []

        async def inner(scope, receive, send):
            seen["headers"] = dict(scope["headers"])
            raw = json.dumps(body or {"ok": True}).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json"), (b"etag", b"x"), (b"content-length", str(len(raw)).encode())]})
            await send({"type": "http.response.body", "body": raw})

        async def send(msg):
            out.append(msg)

        scope = {"type": "http", "path": path, "headers": list(headers), "state": {"profile": 2}}
        await kidvod.handle(self.state(), scope, None, send, inner)
        return out[0]["status"], (json.loads(out[-1]["body"]) if out[-1].get("body") else None), dict(out[0]["headers"]), seen

    async def test_ids(self):
        self.assertEqual((await self.call("/api/vod/movies/2/play"))[0], 403)
        self.assertEqual((await self.call("/api/vod/movies/1/play"))[0], 200)
        self.assertEqual((await self.call("/api/vod/series/9/details"))[0], 403)
        self.assertEqual((await self.call("/api/vod/episodes/70/play"))[0], 200)
        self.assertEqual((await self.call("/api/vod/episodes/71/hls/a/3.ts"))[0], 403)
        self.assertEqual((await self.call("/api/vod/episodes/99/play"))[0], 403)  # unknown episode: blocked

    async def test_body_filter(self):
        st, b, h, seen = await self.call("/api/vod/watchlater", {"items": [{"kind": "movie", "id": 1}, {"kind": "movie", "id": 2}]},
                                        [(b"accept-encoding", b"gzip"), (b"if-none-match", b"x"), (b"cookie", b"a=1")])
        self.assertEqual(b, {"items": [{"kind": "movie", "id": 1}]})
        self.assertNotIn(b"accept-encoding", seen["headers"])
        self.assertNotIn(b"if-none-match", seen["headers"])
        self.assertIn(b"cookie", seen["headers"])
        self.assertNotIn(b"etag", h)
        self.assertEqual(int(h[b"content-length"]), len(json.dumps(b, separators=(",", ":"))))
        st, b, _, _ = await self.call("/api/vod/person/77", {"items": [{"id": 1}, {"id": 3}], "series": [{"id": 8}]})
        self.assertEqual(b["items"], [{"id": 1}])
        st, b, _, _ = await self.call("/api/search", {"movies": {"items": [{"kind": "movie", "id": 3}]}})
        self.assertEqual(b["movies"]["items"], [])


if __name__ == "__main__":
    unittest.main()
