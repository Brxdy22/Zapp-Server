"""dev114 (F6): online subtitle search. Provider (SubDL) through httpx.MockTransport only (no network): query
params, fixed hosts / redirects, size caps; zip checks (traversal, packs, caps), decode, SRT -> clean WebVTT; cache
LRU + picks; key storage never returned / exported / logged; admin + kid gates; routes; info field."""
import asyncio
import io
import json
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
from starlette.requests import Request

from zapp import auth, kids, main, osubs, subprov
from zapp.osubs import OSubs, SubError

import test_certs
import test_state

_S = test_state.Api
_H = test_certs.Handle
KEY = "abcDEF123_key-0000"
SRT = ("1\r\n00:00:01,000 --> 00:00:02,500\r\n<font color=red>Hello</font> <i>world</i>\r\n\r\n"
       "2\r\n00:00:03,000 --> 00:00:04,000\r\n{\\an8}<script>alert(1)</script>Top & <b>bold</b>\r\n\r\n"
       "3\r\n00:00:05,000 --> 00:00:04,000\r\nbackwards\r\n")


def mkzip(files: dict) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


class Convert(unittest.TestCase):
    def test_srt_to_clean_vtt(self):
        v = osubs.to_vtt(SRT)
        self.assertTrue(v.startswith("WEBVTT\n\n00:00:01.000 --> 00:00:02.500\nHello <i>world</i>"))
        self.assertIn("Top &amp; <b>bold</b>", v)
        for bad in ("script", "font", "alert", "\\an8", "backwards"):
            self.assertNotIn(bad, v)
        self.assertEqual(v.count("-->"), 2)

    def test_vtt_input_and_short_times(self):
        v = osubs.to_vtt("WEBVTT\n\nNOTE x\n\n01:02.5 --> 01:03.000 line:0\n<c.yellow>Hi</c>\n")
        self.assertIn("00:01:02.500 --> 00:01:03.000\nHi", v)

    def test_empty(self):
        with self.assertRaises(SubError) as c:
            osubs.to_vtt("just text\n\nno cues")
        self.assertEqual(c.exception.code, "empty")

    def test_decode(self):
        self.assertEqual(osubs.decode("Grüße".encode("utf-8")), "Grüße")
        self.assertEqual(osubs.decode("Grüße “x”".encode("cp1252")), "Grüße “x”")
        self.assertEqual(osubs.decode(b"\xef\xbb\xbfhi"), "hi")
        self.assertEqual(osubs.decode("hé".encode("utf-16")), "hé")
        self.assertEqual(osubs.decode(b"\x81\x8d"), "\x81\x8d")  # not cp1252: latin-1 fallback

    def test_zip_one_file(self):
        self.assertEqual(osubs.extract(mkzip({"Movie.srt": SRT, "readme.txt": "x"}))[0], "Movie.srt")
        self.assertIn("Hello", osubs.convert(mkzip({"a/Movie.srt": SRT.encode("cp1252")})))

    def test_zip_refusals(self):
        cases = [
            (mkzip({"../evil.srt": SRT}), "bad"),
            (mkzip({"/abs.srt": SRT}), "bad"),
            (mkzip({"a\\b.srt": SRT}), "bad"),
            (mkzip({"x.txt": "nope"}), "empty"),
            (mkzip({"a.srt": SRT, "b.srt": SRT}), "pack"),
            (b"not a zip", "bad"),
            (b"PK\x03\x04junk", "bad"),
            (mkzip({"big.srt": "a" * (osubs.FILE_MAX + 10)}), "big"),
            (mkzip({f"f{i}.txt": "x" for i in range(osubs.ENTRIES_MAX + 1)}), "bad"),
            (b"PK" + b"\0" * (subprov.ZIP_MAX + 1), "big"),
        ]
        for data, code in cases:
            with self.assertRaises(SubError, msg=code) as c:
                osubs.extract(data)
            self.assertEqual(c.exception.code, code)

    def test_pack_picks_episode(self):
        z = mkzip({"Show.S01E02.srt": SRT, "Show.S01E03.srt": "x", "Show 1x04.srt": "y"})
        self.assertEqual(osubs.extract(z, 1, 3)[0], "Show.S01E03.srt")
        self.assertEqual(osubs.extract(z, 1, 4)[0], "Show 1x04.srt")
        with self.assertRaises(SubError):
            osubs.extract(z, 2, 3)

    def test_langs_key(self):
        self.assertEqual(osubs.clean_langs("EN, de,xx1,pt-br,en,fr,es"), ["en", "de", "pt-br"])
        self.assertEqual(osubs.clean_langs(""), [])
        self.assertTrue(osubs.ok_key(KEY))
        for bad in ("short", "a b c d e f g h", "x" * 200, 5, None, "key&evil=1x"):
            self.assertFalse(osubs.ok_key(bad))


class Provider(unittest.IsolatedAsyncioTestCase):
    def test_params(self):
        p = subprov.SubDL()
        self.assertEqual(p.params("k", {"kind": "movie", "tmdb": 603, "name": "M", "year": 1999}, ["en", "pt-br"]),
                         {"api_key": "k", "type": "movie", "subs_per_page": 30, "tmdb_id": 603, "languages": "EN,BR_PT"})
        self.assertEqual(p.params("k", {"kind": "movie", "imdb": "tt0133093"}, []),
                         {"api_key": "k", "type": "movie", "subs_per_page": 30, "imdb_id": "tt0133093"})
        self.assertEqual(p.params("k", {"kind": "movie", "name": "Matrix", "year": 1999}, []),
                         {"api_key": "k", "type": "movie", "subs_per_page": 30, "film_name": "Matrix", "year": 1999})
        self.assertEqual(p.params("k", {"kind": "episode", "name": "Show", "year": 2010, "season": 1, "episode": 2}, ["de"]),
                         {"api_key": "k", "type": "tv", "subs_per_page": 30, "film_name": "Show", "season_number": 1,
                          "episode_number": 2, "languages": "DE"})

    def test_items(self):
        p = subprov.SubDL()
        d = {"status": True, "subtitles": [
            {"release_name": "Rel.1080p<x>", "language": "EN", "url": "/subtitle/1-2.zip", "hi": True},
            {"release_name": "dup", "language": "EN", "url": "/subtitle/1-2.zip"},
            {"release_name": "evil", "language": "EN", "url": "https://evil.example/x.zip"},
            {"release_name": "trav", "language": "EN", "url": "/subtitle/../../x.zip"},
            {"release_name": "pack", "language": "DE", "url": "/subtitle/3.zip", "full_season": True},
            {"release_name": "e5", "language": "DE", "url": "/subtitle/4.zip", "episode": 5},
            {"release_name": "br", "language": "BR_PT", "url": "/subtitle/5.zip"}, 7]}
        self.assertEqual(p.items(d, {"kind": "movie"})[0], {"ref": "/subtitle/1-2.zip", "name": "Rel.1080p x",
                                                             "lang": "en", "hi": True, "dl": None})
        self.assertEqual([x["ref"] for x in p.items(d, {"kind": "episode", "episode": 2})],
                         ["/subtitle/1-2.zip", "/subtitle/5.zip"])
        self.assertEqual(p.items(d, {"kind": "movie"})[-1]["lang"], "pt-br")
        self.assertEqual(p.items({"status": False, "error": "can't find movie"}, {}), [])
        with self.assertRaises(subprov.ProviderError):
            p.items({"status": False, "error": "Invalid API key"}, {})
        self.assertIsNone(p.dl_url("https://evil/x.zip"))
        self.assertEqual(p.dl_url("/subtitle/1-2.zip"), "https://dl.subdl.com/subtitle/1-2.zip")

    async def test_fetch_hosts_and_redirects(self):
        hits = []

        def h(req):
            hits.append(str(req.url))
            if req.url.path == "/r-out":
                return httpx.Response(302, headers={"location": "http://127.0.0.1/x"})
            if req.url.path == "/r-in":
                return httpx.Response(302, headers={"location": "/subtitle/ok.zip"})
            if req.url.path == "/big":
                return httpx.Response(200, content=b"x" * 50)
            return httpx.Response(200, content=b"PKdata")

        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            hosts = subprov.SubDL.HOSTS
            self.assertEqual(await subprov.fetch_capped(c, "https://dl.subdl.com/r-in", hosts, 100), b"PKdata")
            for url, cap in (("https://dl.subdl.com/r-out", 100), ("https://evil.example/x", 100),
                             ("http://dl.subdl.com/x", 100), ("https://dl.subdl.com:8443/x", 100),
                             ("https://u@dl.subdl.com/x", 100), ("https://dl.subdl.com/big", 10)):
                with self.assertRaises(subprov.ProviderError, msg=url):
                    await subprov.fetch_capped(c, url, hosts, cap)
        self.assertFalse(any("127.0.0.1" in x or "evil" in x for x in hits))


class Fake:
    """Mock SubDL: records requests, answers search + zip downloads."""

    def __init__(self, zipdata=None, status=200, search=None):
        self.reqs = []
        self.zip = zipdata or mkzip({"m.srt": SRT})
        self.status = status
        self.search = search or {"status": True, "subtitles": [
            {"release_name": "Good.Release", "language": "EN", "url": "/subtitle/11-22.zip", "hi": False},
            {"release_name": "Other", "language": "DE", "url": "/subtitle/33.zip", "hi": True}]}

    def __call__(self, req):
        self.reqs.append(req)
        if req.url.host == "api.subdl.com":
            return httpx.Response(self.status, json=self.search)
        if req.url.host == "dl.subdl.com":
            return httpx.Response(200, content=self.zip)
        return httpx.Response(599)


class Service(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from zapp import db
        self.conn = db.connect(Path(self.tmp.name))
        from zapp.settings import Settings
        Settings(self.conn)
        self.fake = Fake()
        self.os = OSubs(self.conn, Path(self.tmp.name), transport=httpx.MockTransport(self.fake))

    async def asyncTearDown(self):
        await self.os.close()
        self.conn.close()
        self.tmp.cleanup()

    async def test_off_without_key(self):
        self.assertFalse(self.os.on)
        self.assertIsNone(self.os.info_of(5, 1, False))
        with self.assertRaises(SubError) as c:
            await self.os.search(5, {"kind": "movie"}, [])
        self.assertEqual(c.exception.code, "off")
        self.assertEqual(self.fake.reqs, [])

    async def test_flow_cache_pick(self):
        self.os.set_key(KEY)
        self.assertEqual(OSubs(self.conn, Path(self.tmp.name))._key, KEY)  # survives a restart
        self.assertEqual(self.os.info_of(5, 1, False), {"search": True, "list": [], "pick": None})
        self.assertEqual(self.os.info_of(5, 2, True)["search"], False)
        q = {"kind": "movie", "tmdb": 603}
        items = await self.os.search(5, q, ["en"])
        self.assertEqual(len(items), 2)
        await self.os.search(5, q, ["en"])  # memo: one provider call
        self.assertEqual(len(self.fake.reqs), 1)
        self.assertEqual(self.fake.reqs[0].url.params["api_key"], KEY)
        with self.assertRaises(SubError):  # a ref this title's search did not return
            await self.os.get(5, "/subtitle/99.zip", q)
        with self.assertRaises(SubError):
            await self.os.get(6, items[0]["ref"], q)  # another title
        a, b = await asyncio.gather(self.os.get(5, items[0]["ref"], q), self.os.get(5, items[0]["ref"], q))
        self.assertEqual(a, b)
        self.assertEqual(sum(1 for r in self.fake.reqs if r.url.host == "dl.subdl.com"), 1)  # one download
        f = self.os.path_of(5, a["id"])
        self.assertTrue(f.read_text().startswith("WEBVTT"))
        self.assertIsNone(self.os.path_of(6, a["id"]))
        self.assertIsNone(self.os.path_of(5, "../../etc/passwd"))
        self.os.set_pick(5, 1, a["id"])
        self.assertEqual(self.os.info_of(5, 1, False)["pick"], a["id"])
        self.assertEqual(self.os.info_of(5, 2, True), {"search": False, "list": [
            {"id": a["id"], "lang": "en", "name": "Good.Release", "hi": False}], "pick": None})
        with self.assertRaises(SubError):
            self.os.set_pick(6, 1, a["id"])
        self.os.set_pick(5, 1, None)
        self.assertIsNone(self.os.info_of(5, 1, False)["pick"])
        self.os.set_key("")
        self.assertEqual(self.os.info_of(5, 1, False)["search"], False)  # cached subs stay usable
        self.assertIsNone(self.os.info_of(7, 1, False))

    async def test_provider_errors(self):
        self.os.set_key(KEY)
        self.fake.status = 401
        with self.assertRaises(SubError) as c:
            await self.os.search(5, {"kind": "movie"}, [])
        self.assertEqual(c.exception.code, "key")
        self.fake.status = 500
        with self.assertRaises(SubError) as c:
            await self.os.search(5, {"kind": "movie"}, ["de"])
        self.assertEqual(c.exception.code, "down")

    async def test_pack_refused_and_bad_zip(self):
        self.os.set_key(KEY)
        self.fake.zip = mkzip({"../x.srt": SRT})
        items = await self.os.search("e9", {"kind": "episode", "season": 1, "episode": 2}, [])
        with self.assertRaises(SubError) as c:
            await self.os.get("e9", items[0]["ref"], {"season": 1, "episode": 2})
        self.assertEqual(c.exception.code, "bad")
        self.assertEqual(self.os.listed("e9"), [])
        self.assertFalse(any(Path(self.tmp.name, "osubs").glob("*.vtt")) if Path(self.tmp.name, "osubs").exists() else False)

    async def test_lru(self):
        self.os.set_key(KEY)
        old = osubs.MAX_FILES
        osubs.MAX_FILES = 2
        try:
            for t in (1, 2, 3):
                items = await self.os.search(t, {"kind": "movie"}, [])
                s = await self.os.get(t, items[0]["ref"], {})
                self.os.set_pick(t, 1, s["id"])
                await asyncio.sleep(0.01)
            self.assertEqual(self.os.listed(1), [])
            self.assertIsNone(self.os.info_of(1, 1, False)["pick"])
            self.assertEqual(len(list((Path(self.tmp.name) / "osubs").glob("*.vtt"))), 2)
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM osub_pick").fetchone()[0], 2)
        finally:
            osubs.MAX_FILES = old

    async def test_key_never_logged(self):
        self.os.set_key(KEY)
        with self.assertLogs(level=logging.DEBUG) as lg:
            logging.getLogger("zapp").debug("probe")
            self.fake.status = 500
            with self.assertRaises(SubError):
                await self.os.search(5, {"kind": "movie"}, [])
        self.assertFalse(any(KEY in x for x in lg.output))


class Query(unittest.IsolatedAsyncioTestCase):
    async def test_movie_and_episode(self):
        async def meta(mid):
            return {"name": "Matrix", "year": "1999", "tmdb_id": "603", "imdb_id": "tt0133093"}, {}

        async def episode(eid):
            return {"sid": 4, "sname": "Show", "s": 2, "n": 5, "year": None}

        st = SimpleNamespace(vod=SimpleNamespace(_meta=meta),
                             shows=SimpleNamespace(episode=episode, infos={4: (0, {"tmdb_id": 77})}))
        self.assertEqual(await osubs.query_of(st, 9), {"kind": "movie", "name": "Matrix", "year": 1999, "tmdb": 603,
                                                       "imdb": "tt0133093"})
        q = await osubs.query_of(st, "e12")
        self.assertEqual((q["kind"], q["tmdb"], q["season"], q["episode"], q["name"]), ("episode", 77, 2, 5, "Show"))


class Gates(unittest.TestCase):
    def test_admin_and_devices(self):
        self.assertTrue(auth.admin_only("/api/settings/osubs", "PUT"))
        self.assertFalse(auth.admin_only("/api/settings/osubs", "GET"))
        self.assertFalse(auth.admin_only("/api/vod/movies/1/osubs/search", "GET"))
        from zapp import devices
        self.assertTrue(devices.denied("/api/settings/osubs"))  # TVs: no key screen
        self.assertFalse(devices.denied("/api/vod/movies/1/osubs/search"))
        k = kids.Kids.__new__(kids.Kids)
        k.cfg, k.ranks = {2: {}}, {2: (2, 2)}
        self.assertTrue(k.refuse(2, "/api/settings/osubs", "PUT"))

    def test_routes(self):
        src = Path(main.__file__).read_text()
        for kind, pp in (("movies", "mid"), ("episodes", "eid")):
            for tail in ("search", "get", "pick", "{sid:str}.vtt"):
                self.assertIn(f'Route("/api/vod/{kind}/{{{pp}:int}}/osubs/{tail}"', src)
        self.assertIn('Route("/api/settings/osubs", osubs_key, methods=["GET", "PUT"])', src)


class KidGate(unittest.IsolatedAsyncioTestCase):
    state, go = _H.state, _H.run

    async def test_title_gate(self):
        self.assertEqual((await self.go("/api/vod/movies/2/osubs/abcdef0123456789.vtt"))[0], 403)
        self.assertEqual((await self.go("/api/vod/movies/1/osubs/abcdef0123456789.vtt"))[0], 200)


class Handlers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from zapp import db
        from zapp.settings import Settings
        self.conn = db.connect(Path(self.tmp.name))
        Settings(self.conn)
        self.fake = Fake()
        self.os = OSubs(self.conn, Path(self.tmp.name), transport=httpx.MockTransport(self.fake))

        async def meta(mid):
            return {"name": "M", "tmdb_id": 1}, {}

        self.st = SimpleNamespace(osubs=self.os, kids=SimpleNamespace(is_kid=lambda p: p == 2),
                                  vod=SimpleNamespace(_meta=meta), db=self.conn)

    async def asyncTearDown(self):
        await self.os.close()
        self.conn.close()
        self.tmp.cleanup()

    def req(self, pp, method="GET", body=b"", qs=b"", pid=1):
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        return Request({"type": "http", "method": method, "path": "/x", "query_string": qs, "headers": [],
                        "path_params": pp, "app": SimpleNamespace(state=self.st), "state": {"profile": pid}}, receive)

    async def test_key_route(self):
        r = await main.osubs_key(self.req({}))
        self.assertEqual(json.loads(r.body), {"set": False, "provider": "subdl"})
        r = await main.osubs_key(self.req({}, "PUT", json.dumps({"key": KEY}).encode()))
        self.assertEqual(json.loads(r.body), {"set": True, "provider": "subdl"})
        self.assertNotIn(KEY.encode(), r.body)
        self.assertEqual((await main.osubs_key(self.req({}, "PUT", b'{"key": "bad key!"}'))).status_code, 400)
        self.assertEqual((await main.osubs_key(self.req({}, "PUT", b'[1]'))).status_code, 400)
        r = await main.osubs_key(self.req({}, "PUT", b'{"key": ""}'))
        self.assertEqual(json.loads(r.body)["set"], False)

    async def test_search_get_file(self):
        self.assertEqual((await main.osubs_search(self.req({"mid": 5}))).status_code, 404)  # off
        self.os.set_key(KEY)
        self.assertEqual((await main.osubs_search(self.req({"mid": 5}, pid=2))).status_code, 403)  # kid
        r = await main.osubs_search(self.req({"mid": 5}, qs=b"lang=en,de"))
        d = json.loads(r.body)
        self.assertEqual(len(d["items"]), 2)
        self.assertNotIn("tmdb", d["q"])
        self.assertEqual(self.fake.reqs[0].url.params["languages"], "EN,DE")
        ref = d["items"][0]["ref"]
        self.assertEqual((await main.osubs_get(self.req({"mid": 5}, "POST", json.dumps({"ref": ref}).encode(), pid=2))).status_code, 403)
        self.assertEqual((await main.osubs_get(self.req({"mid": 5}, "POST", b'{"ref": "/subtitle/x.zip"}'))).status_code, 400)
        r = await main.osubs_get(self.req({"mid": 5}, "POST", json.dumps({"ref": ref}).encode()))
        sub = json.loads(r.body)["sub"]
        self.assertEqual(self.os.info_of(5, 1, False)["pick"], sub["id"])  # downloaded = picked
        r = await main.osubs_file(self.req({"mid": 5, "sid": sub["id"]}, pid=2))  # kids: cached file OK
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.media_type.startswith("text/vtt"))
        self.assertEqual((await main.osubs_file(self.req({"mid": 6, "sid": sub["id"]}))).status_code, 404)
        r = await main.osubs_pick(self.req({"mid": 5}, "PUT", json.dumps({"id": sub["id"]}).encode(), pid=2))
        self.assertEqual(r.status_code, 200)
        self.assertEqual((await main.osubs_pick(self.req({"mid": 5}, "PUT", b'{"id": "zz"}'))).status_code, 400)
        self.assertEqual((await main.osubs_pick(self.req({"mid": 5}, "PUT", b'{"id": null}'))).status_code, 200)

    async def test_info_field(self):
        async def info(mid, refresh=False, v=""):
            return {"tracks": {}}

        self.st.vod.info = info
        self.st.playback = SimpleNamespace(resume_of=lambda *a: None)
        r = await main.vod_info(self.req({"mid": 5}))
        self.assertNotIn("osubs", json.loads(r.body))  # off + nothing cached: body unchanged
        self.os.set_key(KEY)
        self.assertEqual(json.loads((await main.vod_info(self.req({"mid": 5}))).body)["osubs"]["search"], True)
        self.assertEqual(json.loads((await main.vod_info(self.req({"mid": 5}, pid=2))).body)["osubs"]["search"], False)


class Secret(unittest.TestCase):
    KEYS, setUp, tearDown, export, imp = getattr(_S, "KEYS", ()), _S.setUp, _S.tearDown, _S.export, _S.imp

    def test_not_in_settings_or_export(self):
        o = OSubs(self.conn, Path(self.tmp.name))
        o.set_key(KEY)
        r = self.c.get("/api/settings")
        self.assertNotIn(KEY, r.text)
        d = self.export().json()
        self.assertNotIn(KEY, json.dumps(d))
        self.assertEqual(self.imp(d, "replace").status_code, 200)
        self.assertEqual(OSubs(self.conn, Path(self.tmp.name))._key, KEY)  # replace import keeps it


del _S, _H

if __name__ == "__main__":
    unittest.main()
