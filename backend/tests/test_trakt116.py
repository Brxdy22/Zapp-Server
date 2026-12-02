"""dev116 (F7): Trakt scrobble + watchlist. Provider through httpx.MockTransport only (no network): fixed host +
pinned headers, device-code link + poll, token refresh (single flight, refused -> unlinked), scrobble state machine
(debounce, coalesce, bounded queue, ids only, stop retry), watchlist cache / shelf / toggle, app key never returned /
exported / logged, tokens never returned / logged, gates (admin, devices, kids), resume route ev."""
import asyncio
import io
import json
import logging
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from starlette.requests import Request

from zapp import auth, devices, kids, main, profiles, scrobble, scrobprov
from zapp.scrobble import Scrobble

import test_state

_S = test_state.Api
CID = "cid0123456789abcdef0123456789abcd"
SEC = "sec0123456789abcdef0123456789abcd"
ACC, REF, ACC2, REF2 = "acc-TOKEN-one-1234", "ref-TOKEN-one-1234", "acc-TOKEN-two-5678", "ref-TOKEN-two-5678"
SECRETS = (CID, SEC, ACC, REF, ACC2, REF2, "devcode-XYZ")


class Fake:
    """Trakt stand-in: records every request (method, path, headers, json body)."""

    def __init__(self):
        self.reqs = []
        self.poll = [400, 200]  # device/token answers in order (last repeats)
        self.refresh = 200
        self.scrob = 201
        self.wl = [
            {"listed_at": "2026-01-01T00:00:00.000Z", "type": "movie", "movie": {"ids": {"tmdb": 603, "imdb": "tt0133093"}}},
            {"listed_at": "2026-03-01T00:00:00.000Z", "type": "show", "show": {"ids": {"tmdb": 1399}}},
            {"listed_at": "2026-02-01T00:00:00.000Z", "type": "movie", "movie": {"ids": {"tmdb": 999}}},
            {"listed_at": "2026-02-02T00:00:00.000Z", "type": "season", "season": {"ids": {"tmdb": 5}}},
        ]
        self.wl_status = 200
        self.slow = 0

    def path(self, method):
        return [r[1] for r in self.reqs if method is None or r[0] == method]

    async def __call__(self, req: httpx.Request):
        body = json.loads(req.content) if req.content else None
        self.reqs.append((req.method, req.url.path, dict(req.headers), body, str(req.url)))
        if self.slow:
            await asyncio.sleep(self.slow)
        p = req.url.path
        if p == "/oauth/device/code":
            return httpx.Response(200, json={"device_code": "devcode-XYZ", "user_code": "AB12CD34",
                                             "verification_url": "https://trakt.tv/activate", "expires_in": 600,
                                             "interval": 1})
        if p == "/oauth/device/token":
            st = self.poll.pop(0) if len(self.poll) > 1 else self.poll[0]
            if st == 200:
                return httpx.Response(200, json={"access_token": ACC, "refresh_token": REF, "expires_in": 86400,
                                                 "created_at": int(time.time()), "token_type": "bearer"})
            return httpx.Response(st, json={})
        if p == "/oauth/token":
            await asyncio.sleep(0.02)
            if self.refresh != 200:
                return httpx.Response(self.refresh, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": ACC2, "refresh_token": REF2, "expires_in": 86400,
                                             "created_at": int(time.time())})
        if p == "/oauth/revoke":
            return httpx.Response(200, json={})
        if p == "/users/settings":
            return httpx.Response(200, json={"user": {"username": "viewer"}})
        if p.startswith("/scrobble/"):
            return httpx.Response(self.scrob, json={"action": p.rsplit("/", 1)[1]})
        if p == "/sync/watchlist":
            return httpx.Response(self.wl_status, json=self.wl)
        if p in ("/sync/watchlist/remove",) or (p == "/sync/watchlist" and req.method == "POST"):
            return httpx.Response(201, json={})
        return httpx.Response(404, json={})


class Shelves:
    """by_tmdb / cards_of / tmdb_of of a tiny library: movie 5 = tmdb 603, series 7 = tmdb 1399, movie 6 no tmdb."""

    lib = {("movie", 603): ("movie", 5), ("series", 1399): ("series", 7)}

    def by_tmdb(self, pairs):
        return [self.lib[p] for p in pairs if p in self.lib]

    def cards_of(self, pairs):
        return [{"kind": k, "id": i, "name": f"{k}{i}"} for k, i in pairs]

    def tmdb_of(self, kind, i):
        m = {("movie", 5): 603, ("series", 7): 1399, ("movie", 6): None}
        return ((kind, i) in m, m.get((kind, i)))


def mkstate(conn, fake_kids=(2,)):
    async def meta(mid):
        return ({"name": "M", "tmdb_id": 603, "imdb_id": "tt0133093"} if mid == 5 else {"name": "X"}), {}

    async def episode(eid):
        return {"sid": 7, "sname": "S", "s": 1, "n": 2} if eid == 9 else None

    return SimpleNamespace(kids=SimpleNamespace(is_kid=lambda p: p in fake_kids), vod=SimpleNamespace(_meta=meta),
                           shows=SimpleNamespace(episode=episode, infos={7: (0, {"tmdb_id": 1399})}), db=conn,
                           shelves=Shelves())


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from zapp import db
        from zapp.settings import Settings

        self.conn = db.connect(Path(self.tmp.name))
        Settings(self.conn)
        profiles.Profiles(self.conn)
        self.conn.execute("INSERT OR IGNORE INTO profiles (id, name) VALUES (2, 'Kid'), (3, 'Other')")
        self.conn.commit()
        self.fake = Fake()
        self.st = mkstate(self.conn)
        self.tr = Scrobble(self.conn, self.st, transport=httpx.MockTransport(self.fake))
        self.st.trakt = self.tr
        self.old = (scrobble.DEBOUNCE, scrobble.RETRY_IN)
        scrobble.DEBOUNCE, scrobble.RETRY_IN = 0.01, 0.05
        self.logbuf = io.StringIO()
        self.h = logging.StreamHandler(self.logbuf)
        self.h.setLevel(logging.DEBUG)
        for n in ("zapp", "httpx", "httpcore"):
            logging.getLogger(n).addHandler(self.h)
        logging.getLogger("zapp").setLevel(logging.DEBUG)

    async def asyncTearDown(self):
        await self.tr.close()
        for n in ("zapp", "httpx", "httpcore"):
            logging.getLogger(n).removeHandler(self.h)
        scrobble.DEBOUNCE, scrobble.RETRY_IN = self.old
        # nothing secret ever reached a log line
        out = self.logbuf.getvalue()
        for s in SECRETS:
            self.assertNotIn(s, out)
        self.conn.close()
        self.tmp.cleanup()

    def req(self, path_params=None, method="GET", body=b"", pid=1, path="/x"):
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        return Request({"type": "http", "method": method, "path": path, "query_string": b"", "headers": [],
                        "path_params": path_params or {}, "app": SimpleNamespace(state=self.st),
                        "state": {"profile": pid}}, receive)

    def link_now(self, pid=1, exp=None):
        self.tr.set_app(CID, SEC) if not self.tr.on else None
        self.tr._save(pid, {"access": ACC, "refresh": REF, "expires": exp or time.time() + 86400}, "viewer")

    async def drain(self):
        for _ in range(200):
            if not self.tr.jobs and (self.tr.task is None or self.tr.task.done()):
                return
            await asyncio.sleep(0.01)


class Provider(Base):
    async def test_fixed_host_and_headers(self):
        self.link_now()
        await self.tr.watchlist(1)
        m, p, h, b, url = self.fake.reqs[-1]
        self.assertTrue(url.startswith("https://api.trakt.tv/"))
        self.assertEqual(h["trakt-api-version"], "2")
        self.assertEqual(h["trakt-api-key"], CID)
        self.assertEqual(h["authorization"], f"Bearer {ACC}")
        self.assertNotIn(SEC, url)
        self.assertNotIn(ACC, url)

    def test_items(self):
        it = scrobprov.Trakt.item
        self.assertEqual(it({"kind": "movie", "tmdb": 603, "imdb": "tt1"}), {"movie": {"ids": {"tmdb": 603, "imdb": "tt1"}}})
        self.assertEqual(it({"kind": "episode", "tmdb": 1399, "season": 1, "episode": 2}),
                         {"show": {"ids": {"tmdb": 1399}}, "episode": {"season": 1, "number": 2}})
        self.assertIsNone(it({"kind": "movie"}))
        self.assertIsNone(it({"kind": "episode", "tmdb": None, "season": 1, "episode": 2}))
        self.assertEqual(it({"kind": "series", "tmdb": 5}), {"show": {"ids": {"tmdb": 5}}})

    async def test_watchlist_order_and_kinds(self):
        self.link_now()
        self.assertEqual(await self.tr.watchlist(1), [("series", 1399), ("movie", 999), ("movie", 603)])

    async def test_big_answer_cut(self):
        self.link_now()
        old = scrobprov.BODY_MAX
        scrobprov.BODY_MAX = 50
        try:
            self.assertEqual(await self.tr.watchlist(1), [])  # failed fetch: empty, logged by code only
        finally:
            scrobprov.BODY_MAX = old
        self.assertIn("watchlist: big", self.logbuf.getvalue())


class Link(Base):
    async def test_device_flow(self):
        r = await scrobble.link_route(self.req(method="POST"))
        self.assertEqual(r.status_code, 404)  # no app key: off
        self.tr.set_app(CID, SEC)
        r = await scrobble.link_route(self.req(method="POST"))
        d = json.loads(r.body)
        self.assertEqual(d["pending"]["code"], "AB12CD34")
        self.assertEqual(d["pending"]["url"], "https://trakt.tv/activate")
        self.assertNotIn(b"devcode", r.body)
        r2 = json.loads((await scrobble.link_route(self.req(method="POST"))).body)  # running code: same one, no new ask
        self.assertEqual(r2["pending"]["code"], "AB12CD34")
        self.assertEqual(self.fake.path("POST").count("/oauth/device/code"), 1)
        for _ in range(60):
            if 1 in self.tr.toks:
                break
            await asyncio.sleep(0.1)
        st = json.loads((await scrobble.status_route(self.req())).body)
        self.assertEqual(st, {"app": True, "linked": True, "user": "viewer", "pending": None})
        tok = [r for r in self.fake.reqs if r[1] == "/oauth/device/token"][-1][3]
        self.assertEqual(tok, {"code": "devcode-XYZ", "client_id": CID, "client_secret": SEC})
        self.assertEqual(self.conn.execute("SELECT access, user FROM scrob_tok WHERE pid = 1").fetchone(), (ACC, "viewer"))
        # profiles payload flag, never tokens
        self.assertTrue(self.tr.linked(1))
        r = await scrobble.link_route(self.req(method="DELETE"))
        self.assertFalse(json.loads(r.body)["linked"])
        await asyncio.sleep(0.05)
        self.assertIn("/oauth/revoke", self.fake.path("POST"))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM scrob_tok WHERE pid = 1").fetchone())

    async def test_denied_and_expired(self):
        self.tr.set_app(CID, SEC)
        self.fake.poll = [418]
        await self.tr.link(1)
        await asyncio.sleep(1.3)
        self.assertEqual(self.tr.status(1)["pending"]["err"], "denied")
        self.fake.poll = [410]
        await self.tr.link(1)  # an ended code: a new one
        await asyncio.sleep(1.3)
        self.assertEqual(self.tr.status(1)["pending"]["err"], "expired")
        self.assertEqual(self.fake.path("POST").count("/oauth/device/code"), 2)

    async def test_kid_and_gates(self):
        self.tr.set_app(CID, SEC)
        self.assertEqual((await scrobble.status_route(self.req(pid=2))).status_code, 403)
        self.assertEqual((await scrobble.link_route(self.req(method="POST", pid=2))).status_code, 403)
        self.assertEqual((await scrobble.wl_ids_route(self.req(pid=2))).status_code, 403)
        self.link_now(2)
        self.assertFalse(self.tr.linked(2))  # a kid profile never scrobbles even with a stored token
        self.assertTrue(auth.admin_only("/api/settings/trakt", "PUT"))
        self.assertFalse(auth.admin_only("/api/settings/trakt", "GET"))
        self.assertFalse(auth.admin_only("/api/trakt/link", "POST"))
        self.assertTrue(devices.denied("/api/settings/trakt"))
        self.assertFalse(devices.denied("/api/trakt/link"))
        k = kids.Kids.__new__(kids.Kids)
        k.cfg, k.ranks = {2: {}}, {2: (2, 2)}
        self.assertTrue(k.refuse(2, "/api/trakt", "GET"))
        self.assertTrue(k.refuse(2, "/api/trakt/watchlist/ids", "GET"))

    async def test_new_app_id_drops_links(self):
        self.link_now()
        self.tr.set_app(CID, SEC[::-1])  # same id, new secret: links kept
        self.assertIn(1, self.tr.toks)
        self.tr.set_app(CID[::-1], SEC)
        self.assertEqual(self.tr.toks, {})
        self.assertIsNone(self.conn.execute("SELECT 1 FROM scrob_tok").fetchone())

    async def test_dropped_profile_and_startup_clean(self):
        self.link_now(3)
        self.tr.dropped(3)
        self.assertNotIn(3, self.tr.toks)
        self.link_now(3)
        self.conn.execute("DELETE FROM profiles WHERE id = 3")
        self.conn.commit()
        t2 = Scrobble(self.conn, self.st, transport=httpx.MockTransport(self.fake))
        self.assertNotIn(3, t2.toks)


class Tokens(Base):
    async def test_refresh_single_flight(self):
        self.link_now(exp=time.time() + 60)  # inside the margin
        got = await asyncio.gather(*(self.tr.token(1) for _ in range(5)))
        self.assertEqual(set(got), {ACC2})
        self.assertEqual(self.fake.path("POST").count("/oauth/token"), 1)
        body = [r for r in self.fake.reqs if r[1] == "/oauth/token"][0][3]
        self.assertEqual(body["grant_type"], "refresh_token")
        self.assertEqual(body["redirect_uri"], "urn:ietf:wg:oauth:2.0:oob")
        self.assertEqual(self.conn.execute("SELECT access, refresh FROM scrob_tok WHERE pid = 1").fetchone(), (ACC2, REF2))
        self.assertEqual(self.tr.toks[1]["user"], "viewer")

    async def test_refresh_refused_unlinks(self):
        self.link_now(exp=time.time() + 60)
        self.fake.refresh = 400
        self.assertIsNone(await self.tr.token(1))
        self.assertNotIn(1, self.tr.toks)

    async def test_401_forces_one_refresh(self):
        self.link_now()
        calls = []

        async def fn(c, a, t):
            calls.append(t)
            if len(calls) == 1:
                raise scrobprov.ProviderError("auth", 401)
            return "ok"

        self.assertEqual(await self.tr._api(1, fn), "ok")
        self.assertEqual(calls, [ACC, ACC2])


class Scrob(Base):
    def sent(self):
        return [(r[1].rsplit("/", 1)[1], r[3]) for r in self.fake.reqs if r[1].startswith("/scrobble/")]

    async def test_state_machine(self):
        self.link_now()
        self.tr.progress(1, "movie", 5, 60, 6000, "play")
        await self.drain()
        self.tr.progress(1, "movie", 5, 75, 6000, "play")  # still playing: nothing new
        self.tr.progress(1, "movie", 5, 90, 6000, "pause")
        await self.drain()
        self.tr.progress(1, "movie", 5, 95, 6000, "pause")  # paused again: nothing
        self.tr.progress(1, "movie", 5, 5400, 6000, "stop")
        await self.drain()
        s = self.sent()
        self.assertEqual([a for a, _ in s], ["start", "pause", "stop"])
        self.assertEqual(s[0][1]["movie"], {"ids": {"tmdb": 603, "imdb": "tt0133093"}})
        self.assertEqual(s[0][1]["progress"], 1.0)
        self.assertEqual(s[2][1]["progress"], 90.0)
        self.assertNotIn("1", self.tr.now)

    async def test_episode_ids_and_no_ids(self):
        self.link_now()
        self.tr.progress(1, "episode", 9, 10, 100, "play")
        self.tr.progress(1, "movie", 6, 10, 100, "stop")  # never started + not watched: nothing
        self.tr.progress(1, "movie", 6, 95, 100, "stop")  # watched but no ids: skipped quietly
        await self.drain()
        s = self.sent()
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0][1]["show"], {"ids": {"tmdb": 1399}})
        self.assertEqual(s[0][1]["episode"], {"season": 1, "number": 2})

    async def test_debounce_coalesce_and_order(self):
        self.link_now()
        scrobble.DEBOUNCE = 0.2
        self.tr.progress(1, "movie", 5, 10, 100, "play")
        self.tr.progress(1, "movie", 5, 11, 100, "pause")
        self.tr.progress(1, "movie", 5, 12, 100, "play")
        self.tr.progress(1, "movie", 5, 99, 100, "stop")  # replaces the unsent play
        self.tr.progress(1, "episode", 9, 1, 100, "play")  # next title: own job after the stop
        await asyncio.sleep(0.5)
        await self.drain()
        self.assertEqual([a for a, _ in self.sent()], ["stop", "start"])

    async def test_unlinked_and_failures_never_raise(self):
        self.tr.set_app(CID, SEC)
        r = await self.resume(pid=3, ev="play")
        self.assertEqual(r.status_code, 204)
        self.assertEqual(self.tr.jobs, [])  # unlinked: nothing queued
        self.link_now()
        self.fake.scrob = 500
        self.tr.progress(1, "movie", 5, 95, 100, "stop")
        await asyncio.sleep(0.3)
        await self.drain()
        self.assertEqual(len(self.sent()), 2)  # watched-level stop: retried once, then dropped
        self.assertIn("failed: down", self.logbuf.getvalue())

    async def test_queue_bounded(self):
        self.link_now()
        scrobble.DEBOUNCE = 5
        for i in range(scrobble.QMAX + 10):
            self.tr.progress(1, "movie", 1000 + i, 1, 100, "play")
        self.assertEqual(len(self.tr.jobs), scrobble.QMAX)
        self.tr.jobs.clear()

    async def test_timeout(self):
        self.link_now()
        old = scrobble.SEND_TIMEOUT
        scrobble.SEND_TIMEOUT = 0.05
        self.fake.slow = 0.3
        try:
            self.tr.progress(1, "movie", 5, 10, 100, "play")
            await asyncio.sleep(0.2)
            await self.drain()
        finally:
            scrobble.SEND_TIMEOUT = old
        self.assertIn("failed: TimeoutError", self.logbuf.getvalue())

    async def resume(self, pid=1, ev=None, extra=None):
        reps = []
        self.st.playback = SimpleNamespace(report=lambda *a: reps.append(a))
        d = {"kind": "movie", "id": 5, "pos": 50, "dur": 100, **({"ev": ev} if ev else {}), **(extra or {})}
        return await main.vod_resume(self.req(method="POST", body=json.dumps(d).encode(), pid=pid))

    async def test_resume_route(self):
        self.link_now()
        self.assertEqual((await self.resume(ev="bogus")).status_code, 400)
        self.assertEqual((await self.resume()).status_code, 204)  # old players: no ev, nothing queued
        self.assertEqual(self.tr.jobs, [])
        self.assertEqual((await self.resume(ev="play")).status_code, 204)
        self.assertEqual(len(self.tr.jobs), 1)
        await self.drain()
        self.assertEqual(self.sent()[0][0], "start")


class Watchlist(Base):
    async def test_shelf_ids_toggle_cache(self):
        self.link_now()
        sh = self.st.shelves
        b = await self.tr.shelf(sh, 0, 1)
        d = json.loads(b.raw)
        self.assertEqual([(c["kind"], c["id"]) for c in d["items"]], [("series", 7), ("movie", 5)])
        self.assertFalse(d["more"])
        r = await scrobble.wl_ids_route(self.req())
        self.assertEqual(json.loads(r.body), {"movie": [5], "series": [7]})
        self.assertEqual(self.fake.path("GET").count("/sync/watchlist"), 1)  # cached
        r = await scrobble.wl_one_route(self.req({"kind": "movie", "id": 5}, "DELETE"))
        self.assertEqual(r.status_code, 204)
        self.assertEqual([r for r in self.fake.reqs if r[1] == "/sync/watchlist/remove"][0][3],
                         {"movies": [{"ids": {"tmdb": 603}}]})
        self.assertEqual(json.loads((await scrobble.wl_ids_route(self.req())).body), {"movie": [], "series": [7]})
        self.assertEqual((await scrobble.wl_one_route(self.req({"kind": "movie", "id": 5}, "PUT"))).status_code, 204)
        self.assertEqual(json.loads((await scrobble.wl_ids_route(self.req())).body)["movie"], [5])
        self.assertEqual((await scrobble.wl_one_route(self.req({"kind": "movie", "id": 6}, "PUT"))).status_code, 422)
        self.assertEqual((await scrobble.wl_one_route(self.req({"kind": "movie", "id": 77}, "PUT"))).status_code, 404)
        self.assertEqual((await scrobble.wl_one_route(self.req({"kind": "x", "id": 5}, "PUT"))).status_code, 404)
        self.assertEqual(self.fake.path("GET").count("/sync/watchlist"), 1)

    async def test_unlinked_no_requests(self):
        self.tr.set_app(CID, SEC)
        self.assertIsNone(await self.tr.shelf(self.st.shelves, 0, 3))
        self.assertEqual((await scrobble.wl_ids_route(self.req(pid=3))).status_code, 404)
        self.assertEqual(self.fake.reqs, [])

    async def test_fetch_error_keeps_old(self):
        self.link_now()
        await self.tr.watchlist(1)
        self.tr.wl[1] = (0, self.tr.wl[1][1])  # stale
        self.fake.wl_status = 503
        self.assertEqual(len(await self.tr.watchlist(1)), 3)


class AppKey(Base):
    async def test_route_never_returns_secret(self):
        r = await scrobble.app_route(self.req())
        self.assertEqual(json.loads(r.body), {"set": False, "provider": "trakt"})
        r = await scrobble.app_route(self.req(method="PUT", body=json.dumps({"id": CID, "secret": SEC}).encode()))
        self.assertEqual(json.loads(r.body), {"set": True, "provider": "trakt"})
        for s in (CID, SEC):
            self.assertNotIn(s.encode(), r.body)
        self.assertEqual((await scrobble.app_route(self.req(method="PUT", body=b'{"id": "short", "secret": "x"}'))).status_code, 400)
        # dev117: id alone is fine (secret optional, see test_trakt117.py); a bad secret still is not
        self.assertEqual((await scrobble.app_route(self.req(method="PUT", body=json.dumps({"id": CID, "secret": "x"}).encode()))).status_code, 400)
        self.assertEqual((await scrobble.app_route(self.req(method="PUT", body=b'[1]'))).status_code, 400)
        r = await scrobble.app_route(self.req(method="PUT", body=b'{"id": "", "secret": ""}'))
        self.assertFalse(json.loads(r.body)["set"])

    async def test_status_has_no_tokens(self):
        self.link_now()
        b = (await scrobble.status_route(self.req())).body
        for s in SECRETS:
            self.assertNotIn(s.encode(), b)

    def test_routes(self):
        src = Path(main.__file__).read_text()
        self.assertIn("zscrob.ROUTES", src)
        paths = [p for p, _, _ in scrobble.ROUTES]
        self.assertIn("/api/settings/trakt", paths)
        self.assertIn("/api/trakt/link", paths)


class Secret(unittest.TestCase):
    KEYS, setUp, tearDown, export, imp = getattr(_S, "KEYS", ()), _S.setUp, _S.tearDown, _S.export, _S.imp

    def test_not_in_settings_export_profiles(self):
        tr = Scrobble(self.conn, main._inner.state)
        tr.set_app(CID, SEC)
        tr._save(1, {"access": ACC, "refresh": REF, "expires": time.time() + 86400}, "viewer")
        main._inner.state.trakt = tr
        try:
            r = self.c.get("/api/settings")
            d = self.export().json()
            pr = self.c.get("/api/profiles")
            self.assertEqual(pr.json().get("trakt"), 2)
            for s in SECRETS:
                self.assertNotIn(s, r.text)
                self.assertNotIn(s, json.dumps(d))
                self.assertNotIn(s, pr.text)
            self.assertEqual(self.imp(d, "replace").status_code, 200)
            t2 = Scrobble(self.conn, main._inner.state)
            self.assertTrue(t2.on)  # replace import keeps the app key
            self.assertIn(1, t2.toks)  # and the link
        finally:
            del main._inner.state.trakt


del _S

if __name__ == "__main__":
    unittest.main()
