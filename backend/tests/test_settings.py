"""Settings tab: /api/settings validation + storage, the Data/Server actions, dashboard layout reset. No network."""
import asyncio
import dataclasses
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import db, main, settings
from zapp.logos import Logos
from zapp.settings import DEFAULTS, Settings, clean
from test_shelves import Base


class Clean(unittest.TestCase):
    def test_good_and_unknown(self):
        self.assertEqual(clean({"maxTiles": 2, "skipStep": 30, "autoNext": False, "foo": 1}),
                         {"maxTiles": 2, "skipStep": 30, "autoNext": False})
        self.assertEqual(clean({}), {})
        for a in ("", "teal", "violet"):
            self.assertEqual(clean({"accent": a}), {"accent": a})
        self.assertEqual(DEFAULTS["theme"], "dark")
        for v in ("dark", "light"):
            self.assertEqual(clean({"theme": v}), {"theme": v})

    def test_bad(self):
        for bad in ({"maxTiles": 3}, {"maxTiles": "2"}, {"maxTiles": True}, {"skipStep": 11}, {"autoNext": 1},
                    {"guideWide": "yes"}, {"liveLatency": "fast"},
                    {"accent": "lime"}, {"accent": "#ff0000"}, {"accent": None}, {"accent": 1},
                    {"theme": "system"}, {"theme": ""}, {"theme": True}, [], "x", None):
            self.assertIsNone(clean(bad), bad)

    def test_lang_keys(self):
        self.assertEqual(DEFAULTS["audioLang"], "")
        self.assertEqual(DEFAULTS["subLang"], "")
        good = {"audioLang": "eng", "subLang": "on"}
        self.assertEqual(clean(good), good)
        for v in ("", "en", "deu"):
            self.assertEqual(clean({"audioLang": v, "subLang": v}), {"audioLang": v, "subLang": v})
        for bad in ({"audioLang": "e1"}, {"audioLang": "EN"}, {"audioLang": "e"}, {"audioLang": "engl"},
                    {"audioLang": None}, {"subLang": "o"}, {"subLang": "en "}, {"subLang": 1}):
            self.assertIsNone(clean(bad), bad)


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        app = Starlette(routes=[
            Route("/api/settings", main.settings_get_put, methods=["GET", "PUT"]),
            Route("/api/dashboard/layout", main.dashboard_layout, methods=["GET", "PUT", "DELETE"]),
        ])
        app.state.db = self.conn
        app.state.settings = Settings(self.conn)
        self.c = TestClient(app)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_defaults(self):
        r = self.c.get("/api/settings")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(r.json(), {"settings": DEFAULTS, "saved": []})

    def test_put_partial_persists(self):
        r = self.c.put("/api/settings", json={"skipStep": 20, "liveLatency": "safe"})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["settings"]["skipStep"], 20)
        self.assertEqual(d["settings"]["liveLatency"], "safe")
        self.assertEqual(d["settings"]["maxTiles"], 4)
        self.assertEqual(d["saved"], ["liveLatency", "skipStep"])
        self.c.put("/api/settings", json={"skipStep": 15})
        s = Settings(self.conn).get()  # fresh reader: stored in SQLite
        self.assertEqual((s["settings"]["skipStep"], s["settings"]["liveLatency"]), (15, "safe"))

    def test_put_rejects(self):
        self.assertEqual(self.c.put("/api/settings", json={"maxTiles": 9}).status_code, 400)
        self.assertEqual(self.c.put("/api/settings", content=b"{nope").status_code, 400)
        self.assertEqual(self.c.put("/api/settings", json=[1]).status_code, 400)
        self.assertEqual(self.c.put("/api/settings", content=b" " * 5000).status_code, 413)
        self.assertEqual(self.c.get("/api/settings").json()["saved"], [])

    def test_settings_oversize_body(self):
        """dev105: PUT /api/settings is size-checked before buffering (Content-Length, then the stream cut)."""
        from zapp import settings as zs
        big = b"{" + b" " * (zs.MAX_BODY + 10) + b"}"
        self.assertEqual(self.c.put("/api/settings", content=big).status_code, 413)

        def gen():  # chunked: no Content-Length, cut while reading
            for _ in range(10):
                yield b" " * zs.MAX_BODY
        self.assertEqual(self.c.put("/api/settings", content=gen()).status_code, 413)
        self.assertEqual(self.c.put("/api/settings", json={"maxTiles": 2}).status_code, 200)

    def test_bad_stored_row_falls_back(self):
        self.conn.execute("INSERT INTO settings (key, value) VALUES ('maxTiles', '7'), ('skipStep', 'x{')")
        self.conn.commit()
        self.assertEqual(self.c.get("/api/settings").json(), {"settings": DEFAULTS, "saved": []})

    def test_layout_delete(self):
        lay = {"order": ["a"], "sizes": {}, "locked": False}
        self.c.put("/api/dashboard/layout?tab=catalog", json=lay)
        self.c.put("/api/dashboard/layout", json=lay)
        self.assertEqual(self.c.delete("/api/dashboard/layout?tab=catalog").json(), {"layout": None})
        self.assertIsNone(self.c.get("/api/dashboard/layout?tab=catalog").json()["layout"])
        self.assertIsNotNone(self.c.get("/api/dashboard/layout").json()["layout"])  # other tab kept
        # per-service sub tab layout, own key
        self.c.put("/api/dashboard/layout?tab=svc:Netflix", json=lay)
        self.assertIsNotNone(self.c.get("/api/dashboard/layout?tab=svc:Netflix").json()["layout"])
        self.assertIsNone(self.c.get("/api/dashboard/layout?tab=svc:Hulu").json()["layout"])
        self.assertEqual(self.c.get("/api/dashboard/layout?tab=svc:").status_code, 400)


class Actions(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.state.shelves = self.sh
        self.state.posters = Logos(None, Path(self.tmp.name), "posters")
        self.state.stills = Logos(None, Path(self.tmp.name), "stills")
        self.state.channels = SimpleNamespace(fetched=time.time())
        self.state.guide = SimpleNamespace(fetched=time.time())

    async def test_unknown_action(self):
        app = Starlette(routes=[Route("/api/settings/action/{name}", main.settings_action, methods=["POST"])])
        app.state.x = 1
        r = await asyncio.to_thread(TestClient(app).post, "/api/settings/action/nope")
        self.assertEqual(r.status_code, 404)

    async def test_clear_continue_and_history(self):
        c = self.st.conn
        c.execute("INSERT INTO resume (kind, item, sid, name, pos, dur, updated) VALUES ('movie', 1, NULL, 'x', 50, 100, ?)",
                  (time.time(),))
        c.commit()
        self.play("movie", 1, None, time.time() - 100, 60)
        self.sh.seeds[1] = (time.time(), ["stale"], frozenset())
        self.assertEqual(await settings.clear_continue(self.state), {"rows": 1})
        self.assertEqual(c.execute("SELECT COUNT(*) FROM resume").fetchone()[0], 0)
        self.assertNotIn(1, self.sh.seeds)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM plays").fetchone()[0], 1)  # history kept
        self.assertEqual(await settings.clear_history(self.state), {"rows": 1})
        self.assertEqual(c.execute("SELECT COUNT(*) FROM plays").fetchone()[0], 0)

    async def test_clear_posters(self):
        d = Path(self.tmp.name) / "posters"
        d.mkdir()
        (d / "1.webp").write_bytes(b"x")
        (d / "2.webp").write_bytes(b"y")
        self.state.posters.mem[1] = (b"x", "image/webp")
        self.state.posters.missing[3] = time.time() + 60
        self.assertEqual(await settings.clear_posters(self.state), {"files": 2})  # stills dir missing: 0
        self.assertEqual(list(d.iterdir()), [])
        self.assertEqual((dict(self.state.posters.mem), self.state.posters.missing), ({}, {}))

    async def test_reindex(self):
        calls = []

        async def fake_build(cat):
            calls.append(cat.k.noun)

        for cat in (self.m, self.s):
            cat._build = lambda cat=cat: fake_build(cat)
        r = await settings.reindex(self.state)
        self.assertEqual(r, {"started": True})
        self.assertEqual((self.state.channels.fetched, self.state.guide.fetched), (0, 0))
        await asyncio.gather(self.m.build_task, self.s.build_task)
        self.assertEqual(len(calls), 2)

    async def test_refill_resets_failed(self):
        k = self.m.k
        now = time.time()
        self.conn.execute(f"INSERT OR REPLACE INTO {k.meta} (tmdb_id, ok, fetched) VALUES (101, -1, ?)", (now,))
        self.conn.commit()
        self.m.built_at = 0.0  # not built: reset only, no fill task
        self.s.built_at = 0.0
        r = await settings.refill(self.state)
        self.assertEqual(r, {"started": False, "on": True})
        self.assertEqual(self.conn.execute(f"SELECT fetched FROM {k.meta} WHERE tmdb_id = 101").fetchone()[0], 0)
        self.assertIn(101, self.m._todo(100))
        self.tm.on = False
        self.assertEqual(await settings.refill(self.state), {"started": False, "on": False})


if __name__ == "__main__":
    unittest.main()


class Spa(unittest.TestCase):
    """PWA files from the built frontend: manifest type, service worker never cached long."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "index.html").write_text("<!doctype html>")
        (d / "manifest.webmanifest").write_text('{"name": "Zapp"}')
        (d / "sw.js").write_text("self.addEventListener('fetch', () => {});")
        (d / "assets").mkdir()
        (d / "assets" / "index-abc.js").write_text("x")
        self.old = main.cfg
        main.cfg = dataclasses.replace(main.cfg, dist_dir=d)
        self.c = TestClient(Starlette(routes=[Route("/{path:path}", main.spa)]))

    def tearDown(self):
        main.cfg = self.old
        self.tmp.cleanup()

    def test_manifest_and_sw(self):
        r = self.c.get("/manifest.webmanifest")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"].split(";")[0], "application/manifest+json")
        r = self.c.get("/sw.js")
        self.assertIn("javascript", r.headers["content-type"])
        self.assertEqual(r.headers["cache-control"], "no-cache")
        self.assertIn("immutable", self.c.get("/assets/index-abc.js").headers["cache-control"])
        self.assertEqual(self.c.get("/live/5").text, "<!doctype html>")

    def test_missing_asset_is_404_not_index(self):
        # an old tab asks for a chunk the new build dropped: a real 404 lets it reload, HTML would be cached as JS
        r = self.c.get("/assets/Title-old.js")
        self.assertEqual(r.status_code, 404)
        self.assertNotIn("doctype", r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(self.c.get("/vod/movie/5").text, "<!doctype html>")  # app routes still get the shell
