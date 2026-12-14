"""dev116 (F7): Trakt scrobble + watchlist (provider code in scrobprov.py; Simkl can be one more provider there).

App key: an admin sets the Trakt app's client id + optional secret (Settings > Trakt, web only; dev117: no
secret = client_secret never sent). Stored in the settings
table row "<prov>.app" (not a known settings key: never in GET /api/settings, never in a state export; a replace
import keeps it). GET /api/settings/trakt answers only {"set": bool}. Never logged.

Link (per profile, device-code flow): POST /api/trakt/link asks the provider for a user code; the server polls
the token endpoint at the given interval in the background until the viewer entered the code at trakt.tv/activate
(or it expired / was denied); GET /api/trakt shows the code + link while pending, then "Linked as <user>".
Tokens (access + refresh) live in the scrob_tok table, server side only: never sent to a client, never logged,
never exported; refreshed before expiry (single flight per profile). Linking imports nothing (no history sync).

Scrobble: the VOD player's existing position report (POST /api/vod/resume) carries ev = play | pause | stop; for a
linked profile the server turns it into /scrobble/start | pause | stop (progress %, provider marks watched at
>= 80 %), off the request path: a small bounded queue, one worker task (made on first use), debounce (quick
play / pause flips collapse into the last one), timeouts, failures logged without secrets and dropped (a
watched-level stop is retried once). Titles are named by ids only (movie tmdb / imdb; episode = show tmdb + season +
number); no ids -> skipped quietly. Unlinked profiles: one dict lookup per report, nothing else.

Watchlist: GET /sync/watchlist cached WL_TTL per profile (single flight), shown as the "trakt" shelf (library
titles matched by TMDB id) and as the title page toggle (/api/trakt/watchlist/ids, PUT / DELETE one title).

Kid profiles: no Trakt at all (routes 403, nothing scrobbled, no row, no toggle).
"""
import asyncio
import json
import logging
import re
import time

import httpx
from starlette.responses import JSONResponse, Response

from . import scrobprov
from .body import Body
from .reqbody import capped
from .profiles import of as _pid

log = logging.getLogger("zapp.trakt")

SCHEMA = """CREATE TABLE IF NOT EXISTS scrob_tok (prov TEXT NOT NULL, pid INTEGER NOT NULL, access TEXT NOT NULL,
  refresh TEXT NOT NULL, expires REAL NOT NULL, user TEXT, PRIMARY KEY (prov, pid))"""
_APP_ID = re.compile(r"[A-Za-z0-9_\-]{16,128}")
MARGIN = 3600  # refresh an access token this long before it expires (s)
WL_TTL = 900  # watchlist cache (s)
QMAX = 32  # scrobble jobs waiting
DEBOUNCE = 3.0  # start / pause wait this long for a newer event of the same title (s)
SEND_TIMEOUT = 20  # one scrobble send, refresh included (s)
RETRY_IN = 30  # a failed watched-level stop is sent once more after this (s)
WATCHED = 80.0  # provider marks watched at this progress (%)
IDS_KEEP = 300
PAGE_N = 20
_NS = {"Cache-Control": "no-store"}


def ok_app(cid, secret="") -> bool:
    """dev117: the secret is optional (a public / PKCE Trakt app has none): '' = no secret, else same shape as the id."""
    ok = lambda v: isinstance(v, str) and bool(_APP_ID.fullmatch(v))  # noqa: E731
    return ok(cid) and (secret == "" or ok(secret))


class Scrobble:
    TRANSPORT = None  # tests / the headless launcher only (an httpx transport); production talks to the fixed host

    def __init__(self, conn, state=None, provider="trakt", transport=None):
        self.conn = conn
        self.state = state
        self.prov = scrobprov.PROVIDERS[provider]()
        self.row = f"{self.prov.name}.app"
        self._transport = transport
        self._client = None
        conn.execute(SCHEMA)
        try:  # tokens of profiles that are gone
            conn.execute("DELETE FROM scrob_tok WHERE pid NOT IN (SELECT id FROM profiles)")
        except Exception:
            pass
        conn.commit()
        self.app = self._read_app()
        self.toks = {pid: {"access": a, "refresh": r, "expires": e, "user": u or ""} for pid, a, r, e, u in conn.execute(
            "SELECT pid, access, refresh, expires, user FROM scrob_tok WHERE prov = ?", (self.prov.name,))}
        self.pending = {}  # pid -> link state {dev, code, url, expires, interval, err, task}
        self.locks = {}  # pid -> asyncio.Lock: one refresh at a time
        self.jobs = []  # scrobble queue: [{pid, act, key, pct, due, retry}]
        self.task = None
        self.now = {}  # pid -> (title key, "start" | "pause"): what the provider was last told
        self.ids = {}  # title key -> ids dict (or None: no usable ids)
        self.wl = {}  # pid -> (time, [(kind, tmdb)])
        self.wl_busy = {}  # pid -> running watchlist fetch
        for n in ("httpx", "httpcore"):  # request lines carry URLs: never below WARNING (same rule as osubs.py)
            lg = logging.getLogger(n)
            if lg.level < logging.WARNING:
                lg.setLevel(logging.WARNING)

    # ---------- app key (settings row; never returned, never logged) ----------
    def _read_app(self):
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (self.row,)).fetchone()
        try:
            v = json.loads(row[0]) if row else None
        except ValueError:
            v = None
        sec = v.get("secret") or "" if isinstance(v, dict) else ""
        if isinstance(v, dict) and ok_app(v.get("id"), sec):
            return {"id": v["id"], "secret": sec}
        return None

    @property
    def on(self) -> bool:
        return self.app is not None

    def set_app(self, cid, secret=""):
        """Id (+ optional secret), or both '' (clears). A new client id drops every link (tokens belong to the old app)."""
        old = self.app
        if cid:
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                              (self.row, json.dumps({"id": cid, "secret": secret})))
            self.app = {"id": cid, "secret": secret}
        else:
            self.conn.execute("DELETE FROM settings WHERE key=?", (self.row,))
            self.app = None
        if old is None or self.app is None or old["id"] != cid:
            self.conn.execute("DELETE FROM scrob_tok WHERE prov = ?", (self.prov.name,))
            self.toks.clear()
            for p in list(self.pending):
                self._cancel(p)
            self.now.clear()
            self.wl.clear()
        self.conn.commit()

    def app_status(self) -> dict:
        return {"set": self.on, "provider": self.prov.name}

    def client(self):
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=scrobprov.TIMEOUT, follow_redirects=False, trust_env=False,
                                             transport=self._transport or self.TRANSPORT)
        return self._client

    async def close(self):
        for p in list(self.pending):
            self._cancel(p)
        if self.task is not None:
            self.task.cancel()
        if self._client is not None:
            await self._client.aclose()

    # ---------- profiles ----------
    def is_kid(self, pid) -> bool:
        k = getattr(self.state, "kids", None) if self.state is not None else None
        return k is not None and k.is_kid(pid)

    def linked(self, pid) -> bool:
        """Cheap (dict lookups): scrobble / row / toggle wanted for this profile."""
        return self.app is not None and pid in self.toks and not self.is_kid(pid)

    def status(self, pid) -> dict:
        t = self.toks.get(pid) if self.on else None
        p = self.pending.get(pid)
        pend = None
        if p is not None and t is None:
            pend = {"code": p["code"], "url": p["url"], "expires": int(p["expires"]), "err": p["err"]}
        return {"app": self.on, "linked": t is not None, "user": (t or {}).get("user") or None, "pending": pend}

    def dropped(self, pid):
        """Profile pid was deleted: its link goes (DB row + memory)."""
        self._cancel(pid)
        self._forget(pid)

    def _forget(self, pid):
        self.conn.execute("DELETE FROM scrob_tok WHERE prov = ? AND pid = ?", (self.prov.name, pid))
        self.conn.commit()
        self.toks.pop(pid, None)
        self.now.pop(pid, None)
        self.wl.pop(pid, None)
        self.jobs = [j for j in self.jobs if j["pid"] != pid]

    def _save(self, pid, tok, user=None):
        u = user if user is not None else (self.toks.get(pid) or {}).get("user", "")
        self.toks[pid] = {**tok, "user": u}
        self.conn.execute("INSERT OR REPLACE INTO scrob_tok (prov, pid, access, refresh, expires, user) VALUES "
                          "(?, ?, ?, ?, ?, ?)", (self.prov.name, pid, tok["access"], tok["refresh"], tok["expires"], u))
        self.conn.commit()

    # ---------- link (device code) ----------
    async def link(self, pid) -> dict:
        p = self.pending.get(pid)
        if p is not None and not p["err"] and p["expires"] - time.time() > 30:
            return self.status(pid)
        self._cancel(pid)
        d = await self.prov.device_code(self.client(), self.app)
        p = {"dev": d["dev"], "code": d["code"], "url": d["url"], "expires": time.time() + d["expires_in"],
             "interval": d["interval"], "err": None, "task": None}
        self.pending[pid] = p
        p["task"] = asyncio.get_running_loop().create_task(self._poll(pid, p))
        log.info("%s link started for profile %s", self.prov.name, pid)
        return self.status(pid)

    def _cancel(self, pid):
        p = self.pending.pop(pid, None)
        if p is not None and p["task"] is not None and not p["task"].done():
            p["task"].cancel()

    async def _poll(self, pid, p):
        app = self.app
        while self.pending.get(pid) is p:
            await asyncio.sleep(p["interval"])
            if self.pending.get(pid) is not p or self.app is not app:
                return
            if time.time() > p["expires"]:
                p["err"] = "expired"
                return
            try:
                res, tok = await self.prov.device_token(self.client(), app, p["dev"])
            except scrobprov.ProviderError as e:
                if e.code == "auth":
                    p["err"] = "app"
                    log.warning("%s link: app refused (HTTP %s)", self.prov.name, e.status)
                    return
                continue  # network: keep polling until the code expires
            if res == "slow":
                p["interval"] = min(p["interval"] + 5, 60)
            elif res in ("denied", "expired"):
                p["err"] = res
                log.info("%s link for profile %s: %s", self.prov.name, pid, res)
                return
            elif res == "ok":
                user = ""
                try:
                    user = await self.prov.user(self.client(), app, tok["access"])
                except Exception as e:
                    log.info("%s user name: %s", self.prov.name, type(e).__name__)
                if self.pending.get(pid) is not p:
                    return
                self.pending.pop(pid, None)
                self._save(pid, tok, user)
                self.wl.pop(pid, None)
                log.info("%s linked for profile %s", self.prov.name, pid)
                return

    async def unlink(self, pid):
        self._cancel(pid)
        t = self.toks.get(pid)
        app = self.app
        self._forget(pid)
        if t is not None and app is not None:
            async def rv():
                try:
                    await asyncio.wait_for(self.prov.revoke(self.client(), app, t["access"]), 10)
                except Exception as e:
                    log.info("%s revoke: %s", self.prov.name, type(e).__name__)
            asyncio.get_running_loop().create_task(rv())
        log.info("%s unlinked for profile %s", self.prov.name, pid)

    # ---------- tokens ----------
    async def token(self, pid, force=False):
        """A valid access token of pid (refreshed when near expiry or force), None when unlinked / refused."""
        t = self.toks.get(pid)
        if t is None or self.app is None:
            return None
        if not force and t["expires"] - time.time() > MARGIN:
            return t["access"]
        lk = self.locks.setdefault(pid, asyncio.Lock())
        async with lk:
            t2 = self.toks.get(pid)
            if t2 is None:
                return None
            if t2 is not t or (not force and t2["expires"] - time.time() > MARGIN):
                return t2["access"]  # another caller refreshed it meanwhile
            try:
                tok = await self.prov.refresh(self.client(), self.app, t2["refresh"])
            except scrobprov.ProviderError as e:
                if e.code == "auth":
                    if self.toks.get(pid) is t2:
                        log.warning("%s link of profile %s expired (refresh refused): link again", self.prov.name,
                                    pid)
                        self._forget(pid)
                    return None
                return t2["access"] if t2["expires"] > time.time() and self.toks.get(pid) is t2 else None
            if self.toks.get(pid) is not t2:  # unlinked (or linked again) while the refresh ran: never bring it back
                return None
            self._save(pid, tok)
            log.info("%s token refreshed for profile %s", self.prov.name, pid)
            return tok["access"]

    async def _api(self, pid, fn):
        """fn(client, app, token) with one forced refresh + retry on a 401."""
        tok = await self.token(pid)
        if tok is None:
            raise scrobprov.ProviderError("auth")
        try:
            return await fn(self.client(), self.app, tok)
        except scrobprov.ProviderError as e:
            if e.code != "auth":
                raise
        tok = await self.token(pid, force=True)
        if tok is None:
            raise scrobprov.ProviderError("auth")
        return await fn(self.client(), self.app, tok)

    # ---------- scrobble ----------
    def progress(self, pid, kind, item, pos, dur, ev):
        """VOD position report of a linked profile (event loop, sync, cheap): queue start / pause / stop."""
        if ev not in ("play", "pause", "stop") or not dur:
            return
        key = f"m{item}" if kind == "movie" else f"e{item}"
        pct = round(min(100.0, max(0.0, pos / dur * 100.0)), 2)
        cur = self.now.get(pid)
        same = cur is not None and cur[0] == key
        if ev == "play":
            if same and cur[1] == "start":
                return
            act = "start"
        elif ev == "pause":
            if not (same and cur[1] == "start"):
                return
            act = "pause"
        else:
            if not same and pct < WATCHED:
                return  # never started here and not watched: nothing to tell
            act = "stop"
        if act == "stop":
            self.now.pop(pid, None)
        else:
            self.now[pid] = (key, act)
        self._queue({"pid": pid, "act": act, "key": key, "pct": pct, "retry": False,
                     "due": time.monotonic() + (0 if act == "stop" else DEBOUNCE)})

    def _queue(self, job):
        for j in self.jobs:
            if j["pid"] == job["pid"] and j["key"] == job["key"] and j["act"] != "stop":
                j.update(job)  # debounce: the newest event of this title replaces the unsent one
                break
        else:
            self.jobs.append(job)
            if len(self.jobs) > QMAX:
                drop = next((j for j in self.jobs if j["act"] != "stop"), self.jobs[0])
                self.jobs.remove(drop)
                log.info("%s scrobble queue full: one %s dropped", self.prov.name, drop["act"])
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self):
        while self.jobs:
            j = min(self.jobs, key=lambda x: x["due"])
            wait = j["due"] - time.monotonic()
            if wait > 0:
                await asyncio.sleep(min(wait, DEBOUNCE))
                continue
            self.jobs.remove(j)
            try:
                st = await asyncio.wait_for(self._send(j), SEND_TIMEOUT)
                if st:
                    log.info("%s scrobble %s %s %.0f%%: %s", self.prov.name, j["act"], j["key"], j["pct"], st)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                code = getattr(e, "code", "") or type(e).__name__
                log.warning("%s scrobble %s %s failed: %s", self.prov.name, j["act"], j["key"], code)
                if j["act"] == "stop" and j["pct"] >= WATCHED and not j["retry"] and code in ("down", "TimeoutError") \
                        and self.linked(j["pid"]):
                    self.jobs.append({**j, "retry": True, "due": time.monotonic() + RETRY_IN})

    async def _ids(self, key):
        if key in self.ids:
            return self.ids[key]
        from . import osubs  # query_of: tmdb / imdb (+ season / episode) of a title, from the local index

        mid = int(key[1:]) if key[0] == "m" else key
        try:
            q = await osubs.query_of(self.state, mid)
        except Exception:
            q = None
        obj = self.prov.item(q) if q else None
        if len(self.ids) >= IDS_KEEP:
            self.ids.pop(next(iter(self.ids)))
        self.ids[key] = obj
        return obj

    async def _send(self, j):
        if not self.linked(j["pid"]):
            return 0
        obj = await self._ids(j["key"])
        if obj is None:
            return 0  # no usable ids: skipped quietly
        return await self._api(j["pid"], lambda c, a, t: self.prov.scrobble(c, a, t, j["act"], obj, j["pct"]))

    # ---------- watchlist ----------
    async def watchlist(self, pid) -> list:
        """[(kind, tmdb)] newest first, cached WL_TTL; a failed fetch keeps the old copy (or [])."""
        c = self.wl.get(pid)
        if c is not None and time.monotonic() - c[0] < WL_TTL:
            return c[1]
        f = self.wl_busy.get(pid)
        if f is None:
            async def get():
                try:
                    rows = await asyncio.wait_for(
                        self._api(pid, lambda cl, a, t: self.prov.watchlist(cl, a, t)), 25)
                except Exception as e:
                    log.warning("%s watchlist: %s", self.prov.name, getattr(e, "code", "") or type(e).__name__)
                    old = self.wl.get(pid)
                    rows = old[1] if old else []
                    self.wl[pid] = (time.monotonic() - WL_TTL + 60, rows)  # ask again in a minute
                    return rows
                if pid in self.toks:
                    self.wl[pid] = (time.monotonic(), rows)
                return rows
            f = self.wl_busy[pid] = asyncio.ensure_future(get())
            f.add_done_callback(lambda _f: self.wl_busy.pop(pid, None))
        return await asyncio.shield(f)

    async def shelf(self, shelves, page, pid):
        """Shelf body of the "trakt" row (library titles of the watchlist), None when not linked."""
        if not self.linked(pid):
            return None
        from . import db as dbm

        have = await dbm.run(shelves.by_tmdb, await self.watchlist(pid))  # [(kind, id)] the library has
        part = await dbm.run(shelves.cards_of, have[page * PAGE_N:(page + 1) * PAGE_N])
        from .shelves import CARD_KEYS, _pick

        return Body({"items": [_pick(c, CARD_KEYS) for c in part], "page": page,
                     "more": (page + 1) * PAGE_N < len(have), "seed": None})

    async def ids_of(self, shelves, pid) -> dict:
        from . import db as dbm

        out = {"movie": [], "series": []}
        for k, i in await dbm.run(shelves.by_tmdb, await self.watchlist(pid)):
            out[k].append(i)
        return out

    async def set_one(self, shelves, pid, kind, i, on) -> str:
        """'' ok | 'gone' (not in the library) | 'ids' (no TMDB id) | provider code."""
        from . import db as dbm

        found, tid = await dbm.run(shelves.tmdb_of, kind, i)
        if not found:
            return "gone"
        if not tid:
            return "ids"
        obj = self.prov.item({"kind": kind, "tmdb": tid})
        try:
            await asyncio.wait_for(self._api(pid, lambda c, a, t: self.prov.watch_set(c, a, t, obj, on)), 15)
        except Exception as e:
            code = getattr(e, "code", "") or "down"
            log.warning("%s watchlist %s: %s", self.prov.name, "add" if on else "remove", code)
            return code
        c = self.wl.get(pid)
        if c is not None:
            rows = [r for r in c[1] if r != (kind, tid)]
            self.wl[pid] = (c[0], [(kind, tid)] + rows if on else rows)
        return ""


# ---------- routes ----------
def _svc(request):
    return getattr(request.app.state, "trakt", None)


def _err(code, status):
    return JSONResponse({"error": code}, status_code=status, headers=_NS)


async def _json(request, limit=2048):
    raw = await capped(request, limit)
    try:
        return json.loads(raw) if raw is not None else None
    except ValueError:
        return None


async def app_route(request):
    """GET /api/settings/trakt -> {"set", "provider"} (never the id / secret). PUT {"id", "secret"?} (admin; the
    secret is optional (dev117: missing / null / "" = none, never sent to Trakt then); both "" clears)."""
    tr = _svc(request)
    if tr is None:
        return JSONResponse({"set": False, "provider": "trakt"}, headers=_NS)
    if request.method == "PUT":
        v = await _json(request)
        cid = v.get("id") if isinstance(v, dict) else None
        sec = v.get("secret") if isinstance(v, dict) else None
        sec = "" if sec is None and isinstance(v, dict) else sec
        cid = cid.strip() if isinstance(cid, str) else None
        sec = sec.strip() if isinstance(sec, str) else None
        if cid is None or sec is None or (cid or sec) and not ok_app(cid, sec):
            return _err("bad key", 400)
        tr.set_app(cid, sec)
        log.info("%s app key %s", tr.prov.name, "set" if cid else "cleared")
    return JSONResponse(tr.app_status(), headers=_NS)


def _ctx(request):
    """(service, pid, error)."""
    tr, pid = _svc(request), _pid(request)
    if tr is None:
        return None, pid, _err("off", 404)
    if tr.is_kid(pid):
        return tr, pid, _err("kid", 403)
    return tr, pid, None


async def status_route(request):
    """GET /api/trakt -> {app, linked, user, pending: {code, url, expires, err} | null} of the active profile."""
    tr, pid, err = _ctx(request)
    if err:
        return err
    return JSONResponse(tr.status(pid), headers=_NS)


async def link_route(request):
    """POST /api/trakt/link: start (or show the running) device-code link. DELETE: unlink / cancel."""
    tr, pid, err = _ctx(request)
    if err:
        return err
    if request.method == "DELETE":
        await tr.unlink(pid)
        return JSONResponse(tr.status(pid), headers=_NS)
    if not tr.on:
        return _err("off", 404)
    try:
        return JSONResponse(await tr.link(pid), headers=_NS)
    except scrobprov.ProviderError as e:
        log.warning("%s link start: %s", tr.prov.name, e.code)
        return _err("app" if e.code == "auth" else "down", 502)


async def wl_ids_route(request):
    """GET /api/trakt/watchlist/ids -> {"movie": [ids], "series": [ids]} (library titles on the watchlist)."""
    tr, pid, err = _ctx(request)
    if err:
        return err
    if not tr.linked(pid):
        return _err("off", 404)
    return JSONResponse(await tr.ids_of(request.app.state.shelves, pid), headers=_NS)


async def wl_one_route(request):
    """PUT / DELETE /api/trakt/watchlist/<movie|series>/<id>: add / remove one library title. 204."""
    tr, pid, err = _ctx(request)
    if err:
        return err
    if not tr.linked(pid):
        return _err("off", 404)
    pp = request.path_params
    if pp["kind"] not in ("movie", "series"):
        return _err("unknown title", 404)
    code = await tr.set_one(request.app.state.shelves, pid, pp["kind"], pp["id"], request.method == "PUT")
    if code == "gone":
        return _err("unknown title", 404)
    if code == "ids":
        return _err("no ids", 422)
    if code:
        return _err(code, 502)
    return Response(status_code=204, headers=_NS)


ROUTES = (
    ("/api/settings/trakt", app_route, ["GET", "PUT"]),
    ("/api/trakt", status_route, ["GET"]),
    ("/api/trakt/link", link_route, ["POST", "DELETE"]),
    ("/api/trakt/watchlist/ids", wl_ids_route, ["GET"]),
    ("/api/trakt/watchlist/{kind}/{id:int}", wl_one_route, ["PUT", "DELETE"]),
)
