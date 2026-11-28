"""dev111 (F3): smart home rows from saved Refine filters. Row query == grid query (same params, same order, first
ROW_N), memo + ETag, kid cap in SQL (and a kind the cap shuts answers empty), prefs smartRows cleaner (types, caps,
unknown keys dropped, stale values kept quietly), PUT + export/import round trip. No network."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.requests import Request

from zapp import catalog, db, kidvod, main, profiles
from zapp.catalog import Catalog
from zapp.certs import Certs

import test_profiles
import test_state

_A = test_profiles.Api
_S = test_state.Api


def items(r):
    return [i["id"] for i in json.loads(r.body)["items"]]


class Rows(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, c, None)
        self.s = Catalog(None, c, None, kind="series")
        self.m.built_at = self.s.built_at = 1.0
        rows = []
        for i in range(1, 71):  # 70 movies: more than one grid page (60) and the row size (20)
            g = "|Action|" if i % 2 else "|Comedy|"
            rows.append((i, f"T{i:03d}", f"t{i:03d}", f"t{i:03d}", 1950 + i % 60, 1000 + i, g, i % 10 + 0.5, i))
        c.executemany("INSERT INTO movies (id, name, sname, fname, year, tmdb_id, genres, rating, pop) "
                      "VALUES (?,?,?,?,?,?,?,?,?)", rows)
        c.executemany("INSERT INTO series (id, name, sname, fname, year, tmdb_id, genres, pop) VALUES (?,?,?,?,?,?,?,?)",
                      [(8, "Cubs", "cubs", "cubs", 2001, 801, "|Kids|", 3), (9, "Crime", "crime", "crime", 2002, 802,
                                                                            "|Crime|", 9)])
        c.commit()
        self.ce = Certs(c, None, {"movie": self.m, "series": self.s})
        self.ce.note_many([("movie", 1001, "G"), ("movie", 1003, "PG"), ("movie", 1004, "R"), ("series", 801, "TV-Y")])
        self.kids = None

    async def asyncTearDown(self):
        await self.m.close()
        await self.s.close()
        self.conn.close()
        self.tmp.cleanup()

    def _req(self, qs, path, pid=1):
        state = SimpleNamespace(catalog=self.m, series=self.s, playback=None, certs=self.ce, kids=self.kids,
                                posters=SimpleNamespace(prefetch=lambda p: None))
        return Request({"type": "http", "method": "GET", "path": path, "query_string": qs.encode(),
                        "headers": [], "app": SimpleNamespace(state=state), "state": {"profile": pid}})

    async def _both(self, qs, kind="movie", pid=1):
        p = "movies" if kind == "movie" else "series"
        g = await main._vod_list(self._req(qs, f"/api/vod/{p}", pid), kind)
        r = await main._vod_row(self._req(qs, f"/api/vod/{p}/row", pid), kind)
        return g, r

    async def test_row_equals_grid(self):
        for qs in ("sort=popular", "sort=name&genre=Action", "sort=rating&min_rating=5", "year_from=1990&year_to=2000",
                   "genre=Action,Comedy&gmode=any&sort=added", "sort=trending", "q=t01&sort=name", ""):
            g, r = await self._both(qs)
            self.assertEqual(items(r), items(g)[:catalog.ROW_N], qs)
            self.assertEqual(json.loads(r.body)["count"], json.loads(g.body)["count"], qs)
            self.assertLessEqual(len(items(r)), 20)
        g, r = await self._both("sort=name")
        self.assertEqual(len(items(r)), 20)
        self.assertEqual(json.loads(r.body)["count"], 70)

    async def test_stale_filter_is_empty(self):
        g, r = await self._both("genre=Gone")
        self.assertEqual(items(r), [])
        self.assertEqual(json.loads(r.body)["count"], 0)

    async def test_memo_and_etag(self):
        r1 = await main._vod_row(self._req("sort=name", "/api/vod/movies/row"), "movie")
        b1 = await self.m.arow(**await main._list_kw(self._req("sort=name", "/x"), "movie",
                                                       {"sort": "name"}, "", 1))
        b2 = await self.m.arow(sort="name", q="", year_from=None, year_to=None, min_rating=None, genres=(),
                               all_genres=True, tmdb=False, page=1, category="", coll=0)
        self.assertIs(b1, b2)  # one body per filter
        et = r1.headers["etag"]
        req = Request({"type": "http", "method": "GET", "path": "/api/vod/movies/row", "query_string": b"sort=name",
                       "headers": [(b"if-none-match", et.encode())],
                       "app": SimpleNamespace(state=SimpleNamespace(catalog=self.m, series=self.s, playback=None,
                                                                    kids=None, posters=SimpleNamespace(
                                                                        prefetch=lambda p: None)))})
        self.assertEqual((await main._vod_row(req, "movie")).status_code, 304)
        self.m._bump(force=True)  # new index generation: memo dropped
        self.assertIsNot(await self.m.arow(sort="name", page=1), b1)

    async def test_kid_cap(self):
        self.kids = SimpleNamespace(cfg={3: {}}, ranks={3: (2, 0)}, is_kid=lambda pid: pid == 3)
        g, r = await self._both("sort=name", pid=3)
        self.assertEqual(sorted(items(r)), [1, 3])  # G + PG only; R and unrated never
        self.assertEqual(items(r), items(g)[:20])
        g, r = await self._both("sort=name", pid=1)
        self.assertEqual(len(items(r)), 20)  # adults: no cap
        r = await main._vod_row(self._req("", "/api/vod/series/row", 3), "series")
        self.assertEqual(items(r), [])  # series cap 0: empty (kids.refuse stops the path before, too)
        self.assertIn("/api/vod/movies/row", kidvod.LISTS)

    async def test_not_ready(self):
        self.m.built_at = 0
        r = await main._vod_row(self._req("", "/api/vod/movies/row"), "movie")
        self.assertEqual(items(r), [])


ROW = {"id": "a1", "name": "Late night", "kind": "movie", "on": True,
       "f": {"sort": "rating", "minr": "7", "g": ["Action"], "yf": "1990", "yt": "1999", "coll": "1"}}


class Clean(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(profiles.clean_prefs({"smartRows": [ROW]}), {"smartRows": [ROW]})
        self.assertEqual(profiles.clean_prefs({"smartRows": []}), {"smartRows": []})

    def test_drops_quietly(self):
        rows = [
            {**ROW, "x": 1, "f": {**ROW["f"], "bogus": "1", "ws": "nope", "yf": "abc"}},  # unknown / bad values out
            {**ROW},  # duplicate id
            {"id": "BAD ID", "name": "x", "kind": "movie"},
            {"id": "b2", "name": "   ", "kind": "movie"},
            {"id": "b3", "name": "x", "kind": "music"},
            {"id": "b4", "name": "Shows\n\tnew " + "y" * 80, "kind": "series", "on": False,
             "f": {"coll": "1", "sort": "relevance", "g": "Drama"}},
            "junk",
        ]
        v = profiles.clean_prefs({"smartRows": rows})["smartRows"]
        self.assertEqual([r["id"] for r in v], ["a1", "b4"])
        self.assertEqual(v[0], {**ROW, "f": {k: x for k, x in ROW["f"].items() if k != "yf"}})  # bad yf dropped
        self.assertEqual(v[1]["f"], {"sort": "popular"})  # series: no coll; Best match without q; g not a list
        self.assertFalse(v[1]["on"])
        self.assertEqual(len(v[1]["name"]), profiles.SMART_NAME)
        self.assertNotIn("\n", v[1]["name"])

    def test_cap_and_refuse(self):
        many = [{**ROW, "id": f"r{i}"} for i in range(30)]
        self.assertEqual(len(profiles.clean_prefs({"smartRows": many})["smartRows"]), profiles.SMART_MAX)
        for bad in ({"a": 1}, "rows", 3, None):
            self.assertIsNone(profiles.clean_prefs({"smartRows": bad}), bad)

    def test_genres_capped(self):
        v = profiles.clean_prefs({"smartRows": [{**ROW, "f": {"g": [f"G{i}" for i in range(20)] + [5]}}]})
        self.assertEqual(len(v["smartRows"][0]["f"]["g"]), 10)


class Route(unittest.TestCase):
    KEYS, setUp, tearDown, add = _A.KEYS, _A.setUp, _A.tearDown, _A.add

    def test_put_per_profile(self):
        r = self.c.put("/api/profiles/prefs", json={"smartRows": [ROW, {**ROW, "id": "zz", "kind": "x"}]})
        self.assertEqual(r.json()["prefs"]["smartRows"], [ROW])
        b = self.add("B")["id"]
        self.assertNotIn("smartRows", self.c.get("/api/profiles/prefs", headers={"X-Zapp-Profile": str(b)}).json()["prefs"])
        self.assertEqual(self.c.put("/api/profiles/prefs", json={"smartRows": {"a": 1}}).status_code, 400)
        self.assertEqual(profiles.Profiles(self.conn).prefs_of(1)["smartRows"], [ROW])


class StateRoundTrip(unittest.TestCase):
    KEYS, setUp, tearDown, export, imp = getattr(_S, "KEYS", ()), _S.setUp, _S.tearDown, _S.export, _S.imp

    def test_export_import_validated(self):
        self.pr.set_prefs(1, {"smartRows": [ROW]})
        d = self.export().json()
        self.assertEqual(d["data"]["profiles"][0]["prefs"]["smartRows"], [ROW])
        self.conn.execute("DELETE FROM meta WHERE key = 'prefs'")
        self.conn.commit()
        self.pr.prefs.clear()
        edited = json.loads(json.dumps(d))
        edited["data"]["profiles"][0]["prefs"]["smartRows"] = [
            {**ROW, "extra": True, "f": {**ROW["f"], "junk": 1}}, {"id": "q", "name": 5, "kind": "movie"}] + [
            {**ROW, "id": f"m{i}"} for i in range(20)]
        self.assertEqual(self.imp(edited, "merge").status_code, 200)
        got = self.pr.prefs_of(1)["smartRows"]
        self.assertEqual(got[0], ROW)  # unknown keys dropped
        self.assertEqual(len(got), profiles.SMART_MAX)
        bad = json.loads(json.dumps(d))
        bad["data"]["profiles"][0]["prefs"]["smartRows"] = "nope"
        self.assertEqual(self.imp(bad).status_code, 400)


del _A, _S

if __name__ == "__main__":
    unittest.main()
