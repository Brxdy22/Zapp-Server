"""dev115: SubDL real answer shape (verified live 2026-12): subtitle url is a relative path WITH an api_key query
string. Before dev115 the ref check dropped every row (search empty). The key inside provider urls must never reach a
ref, the search memo, the cache table, a log, an error or a client answer. MockTransport only (no network)."""
import json
import logging
import tempfile
import unittest
from pathlib import Path

import httpx

from zapp import subprov
from zapp.osubs import OSubs, SubError

from test_osubs114 import KEY, Fake, mkzip, SRT

URLKEY = "FAKEurlKEY9876zz"  # the key SubDL echoes inside each url (fake)


def real_answer(kind="movie"):
    """The exact real SubDL search shape (fields + types as seen live), fake key."""
    movie = kind == "movie"
    sub = lambda sid, rel, lang, code, hi, season=0, ep=None: {  # noqa: E731
        "release_name": rel, "name": f"SUBDL::{rel}.zip", "lang": lang, "author": "someone",
        "url": f"/subtitle/{sid}.zip?api_key={URLKEY}", "subtitlePage": f"/s/info/abc/x/{lang.lower()}/{sid}",
        "season": season, "episode": ep, "language": code, "framerate": 0, "fps": None, "hi": hi}
    if movie:
        subs = [sub("3602674-8520054", "The.Matrix.1999.1080p.BluRay", "English", "EN", False),
                sub("3602675-8520055", "The.Matrix.1999.SDH", "English", "EN", True),
                sub("3602676-8520056", "Matrix.1999.DE", "German", "DE", False)]
    else:
        subs = [sub("900-1", "Show.S02E05.WEB", "English", "EN", False, 2, 5),
                sub("900-2", "Show.S02E06.WEB", "English", "EN", False, 2, 6),
                sub("900-3", "Show.S01E05.WEB", "English", "EN", False, 1, 5),
                sub("900-4", "Show.S02.Pack", "English", "EN", False, 2, None)]
    return {"status": True, "results": [{"sd_id": 1, "name": "The Matrix", "type": kind, "imdb_id": "tt0133093",
                                         "tmdb_id": 603, "release_date": "1999-03-30", "year": 1999}],
            "subtitles": subs, "totalPages": 1, "currentPage": 1}


class RealShape(unittest.TestCase):
    def test_movie_items(self):
        items = subprov.SubDL().items(real_answer(), {"kind": "movie", "tmdb": 603})
        self.assertEqual([x["ref"] for x in items],
                         ["/subtitle/3602674-8520054.zip", "/subtitle/3602675-8520055.zip",
                          "/subtitle/3602676-8520056.zip"])
        self.assertEqual(items[0], {"ref": "/subtitle/3602674-8520054.zip", "name": "The.Matrix.1999.1080p.BluRay",
                                    "lang": "en", "hi": False, "dl": None})
        self.assertTrue(items[1]["hi"])
        self.assertEqual(items[2]["lang"], "de")
        self.assertNotIn(URLKEY, json.dumps(items))

    def test_episode_items(self):
        items = subprov.SubDL().items(real_answer("tv"), {"kind": "episode", "season": 2, "episode": 5})
        self.assertEqual([x["name"] for x in items], ["Show.S02E05.WEB", "Show.S02.Pack"])
        self.assertNotIn(URLKEY, json.dumps(items))

    def test_ref_of(self):
        p = subprov.SubDL()
        self.assertEqual(p.ref_of(f"/subtitle/1-2.zip?api_key={URLKEY}#x"), "/subtitle/1-2.zip")
        self.assertEqual(p.ref_of(f"https://dl.subdl.com/subtitle/1-2.zip?api_key={URLKEY}"), "/subtitle/1-2.zip")
        for bad in ("https://evil.example/subtitle/1.zip", "http://dl.subdl.com/subtitle/1.zip",
                    "//evil.example/subtitle/1.zip", "/subtitle/../x.zip?a=1", "/other/1.zip", None, 5,
                    "https://u@dl.subdl.com/subtitle/1.zip", "https://dl.subdl.com:8443/subtitle/1.zip"):
            self.assertIsNone(p.ref_of(bad), bad)
        self.assertEqual(p.dl_url("/subtitle/1-2.zip"), "https://dl.subdl.com/subtitle/1-2.zip")
        self.assertIsNone(p.dl_url(f"/subtitle/1-2.zip?api_key={URLKEY}"))


class RealFlow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from zapp import db
        from zapp.settings import Settings
        self.conn = db.connect(Path(self.tmp.name))
        Settings(self.conn)
        self.fake = Fake(zipdata=mkzip({"m.srt": SRT}), search=real_answer())
        self.os = OSubs(self.conn, Path(self.tmp.name), transport=httpx.MockTransport(self.fake))
        self.os.set_key(KEY)

    async def asyncTearDown(self):
        await self.os.close()
        self.conn.close()
        self.tmp.cleanup()

    async def test_search_get_no_key_leak(self):
        q = {"kind": "movie", "tmdb": 603}
        with self.assertLogs(level=logging.DEBUG) as lg:
            logging.getLogger("zapp").debug("probe")
            items = await self.os.search(5, q, ["en"])
            self.assertEqual(len(items), 3)
            got = await self.os.get(5, items[0]["ref"], q)
            self.fake.status = 500  # error path too
            self.os.found.clear()
            with self.assertRaises(SubError) as c:
                await self.os.search(5, q, ["de"])
        dl = [r for r in self.fake.reqs if r.url.host == "dl.subdl.com"]
        self.assertEqual([str(r.url) for r in dl], ["https://dl.subdl.com/subtitle/3602674-8520054.zip"])
        for blob in (json.dumps(items), json.dumps(got), json.dumps(self.os.info_of(5, 1, False)),
                     repr(self.os.refs), repr(self.os.found), str(c.exception), "\n".join(lg.output),
                     repr(self.conn.execute("SELECT * FROM osubs").fetchall())):
            self.assertNotIn(URLKEY, blob)
            self.assertNotIn(KEY, blob)
        self.assertTrue(self.os.path_of(5, got["id"]).read_text().startswith("WEBVTT"))
        for f in Path(self.tmp.name).rglob("*.vtt"):
            self.assertNotIn(URLKEY, f.read_text())


if __name__ == "__main__":
    unittest.main()
