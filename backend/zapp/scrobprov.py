"""dev116 (F7): watch-tracking providers (scrobble + watchlist). One small class per provider, chosen by name in
PROVIDERS; scrobble.py holds everything else (app key + per-profile tokens, link flow, scrobble queue, watchlist
cache, routes). Add Simkl later: a class with the same methods (device_code / device_token / refresh / revoke /
user / scrobble / watchlist / watch_set) and an entry in PROVIDERS.

SSRF safe: every call goes to the fixed https API host (no client URLs, no redirects followed). Secrets: the
client id rides in the trakt-api-key header, the client secret and tokens only in JSON bodies / the Authorization
header, never in a URL (no secret set = no client_secret field at all); errors carry only a code, never a URL, header or body."""
import json
import time

import httpx

from . import __version__

TIMEOUT = httpx.Timeout(10, connect=5)
BODY_MAX = 2 * 1024 * 1024  # bytes of one answer (a big watchlist is ~300 KB)
LIST_MAX = 1000  # watchlist entries read


class ProviderError(Exception):
    """code: 'auth' (token / app refused: 401, invalid grant), 'down' (network / 5xx / bad answer), 'big', 'gone'
    (404: the title is unknown to the provider)."""

    def __init__(self, code, status=0):
        super().__init__(code)
        self.code = code
        self.status = status


def _int(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _cred(app) -> dict:
    """OAuth body credentials. dev117: the client secret is optional (public / PKCE app): with none, the field is
    left out entirely (never sent empty)."""
    d = {"client_id": app["id"]}
    if app.get("secret"):
        d["client_secret"] = app["secret"]
    return d


class Trakt:
    name = "trakt"
    API = "https://api.trakt.tv"
    HOST = "api.trakt.tv"
    VERIFY = "https://trakt.tv/activate"  # shown when the device answer has no (or a foreign) verification_url
    REDIRECT = "urn:ietf:wg:oauth:2.0:oob"

    @staticmethod
    def headers(cid, token=None) -> dict:
        h = {"Content-Type": "application/json", "trakt-api-version": "2", "trakt-api-key": cid,
             "User-Agent": f"Zapp/{__version__}"}
        if token:
            h["Authorization"] = f"Bearer {token}"
        return h

    async def call(self, client: httpx.AsyncClient, method, path, cid, token=None, body=None):
        """(status, json or None). Fixed host, no redirects, answer cut at BODY_MAX. Network trouble -> down."""
        assert path.startswith("/") and "//" not in path and "?" not in path
        data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        try:
            async with client.stream(method, self.API + path, headers=self.headers(cid, token), content=data) as r:
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > BODY_MAX:
                        raise ProviderError("big", r.status_code)
                st = r.status_code
        except httpx.HTTPError:
            raise ProviderError("down") from None
        try:
            return st, (json.loads(buf) if buf else None)
        except ValueError:
            return st, None

    @staticmethod
    def _tok(d):
        """Token answer -> {access, refresh, expires (epoch s)}; ProviderError down when it is malformed."""
        if not isinstance(d, dict):
            raise ProviderError("down")
        a, r = d.get("access_token"), d.get("refresh_token")
        exp = _int(d.get("expires_in")) or 86400
        at = _int(d.get("created_at"))
        if not (isinstance(a, str) and isinstance(r, str) and 0 < len(a) <= 512 and 0 < len(r) <= 512):
            raise ProviderError("down")
        now = time.time()
        base = at if at and abs(at - now) < 3600 else now  # a clock-skewed created_at never extends the life
        return {"access": a, "refresh": r, "expires": base + exp}

    # ---------- device-code link ----------
    async def device_code(self, client, app) -> dict:
        """{dev, code, url, expires_in, interval}."""
        st, d = await self.call(client, "POST", "/oauth/device/code", app["id"], body={"client_id": app["id"]})
        if st in (401, 403):
            raise ProviderError("auth", st)
        if st != 200 or not isinstance(d, dict):
            raise ProviderError("down", st)
        dev, code = d.get("device_code"), d.get("user_code")
        if not (isinstance(dev, str) and isinstance(code, str) and 0 < len(dev) <= 200 and 0 < len(code) <= 20):
            raise ProviderError("down", st)
        url = d.get("verification_url")
        if not (isinstance(url, str) and url.startswith("https://trakt.tv/")):
            url = self.VERIFY
        return {"dev": dev, "code": code, "url": url, "expires_in": min(_int(d.get("expires_in")) or 600, 1800),
                "interval": min(max(_int(d.get("interval")) or 5, 1), 60)}

    async def device_token(self, client, app, dev):
        """('ok', tok) | ('wait', None) | ('slow', None) | ('denied', None) | ('expired', None)."""
        st, d = await self.call(client, "POST", "/oauth/device/token", app["id"],
                                body={"code": dev, **_cred(app)})
        if st == 200:
            return "ok", self._tok(d)
        if st == 400:
            return "wait", None
        if st == 429:
            return "slow", None
        if st == 418:
            return "denied", None
        if st in (404, 409, 410):
            return "expired", None
        if st in (401, 403):
            raise ProviderError("auth", st)
        raise ProviderError("down", st)

    async def refresh(self, client, app, refresh) -> dict:
        st, d = await self.call(client, "POST", "/oauth/token", app["id"], body={
            "refresh_token": refresh, **_cred(app),
            "redirect_uri": self.REDIRECT, "grant_type": "refresh_token"})
        if st == 200:
            return self._tok(d)
        if st in (400, 401, 403):
            raise ProviderError("auth", st)  # invalid grant: the link is gone
        raise ProviderError("down", st)

    async def revoke(self, client, app, access):
        await self.call(client, "POST", "/oauth/revoke", app["id"],
                        body={"token": access, **_cred(app)})

    async def user(self, client, app, token) -> str:
        st, d = await self.call(client, "GET", "/users/settings", app["id"], token)
        self._ok(st)
        u = (d or {}).get("user") if isinstance(d, dict) else None
        n = u.get("username") if isinstance(u, dict) else None
        return n[:64] if isinstance(n, str) else ""

    @staticmethod
    def _ok(st):
        if st == 401:
            raise ProviderError("auth", st)
        if st == 404:
            raise ProviderError("gone", st)
        if not 200 <= st < 300:
            raise ProviderError("down", st)

    # ---------- scrobble ----------
    @staticmethod
    def item(ids: dict):
        """Scrobble / watchlist object of a title, None when it has no usable ids.
        ids: {kind: movie|episode|series, tmdb, imdb, season, episode}."""
        k = ids.get("kind")
        if k == "movie":
            o = {x: ids[x] for x in ("tmdb", "imdb") if ids.get(x)}
            return {"movie": {"ids": o}} if o else None
        if k == "series":
            o = {x: ids[x] for x in ("tmdb", "imdb") if ids.get(x)}
            return {"show": {"ids": o}} if o else None
        if k == "episode" and ids.get("tmdb") and ids.get("season") is not None and ids.get("episode"):
            return {"show": {"ids": {"tmdb": ids["tmdb"]}},
                    "episode": {"season": ids["season"], "number": ids["episode"]}}
        return None

    async def scrobble(self, client, app, token, act, obj, pct) -> int:
        """act: start | pause | stop. 2xx / 409 (already scrobbled) -> status; 401 auth; 404 gone; else down."""
        body = {**obj, "progress": round(min(max(pct, 0.0), 100.0), 2), "app_version": __version__}
        st, _ = await self.call(client, "POST", f"/scrobble/{act}", app["id"], token, body)
        if st == 409:
            return st
        self._ok(st)
        return st

    # ---------- watchlist ----------
    async def watchlist(self, client, app, token) -> list:
        """[(kind 'movie'|'series', tmdb id)], newest first (listed_at), movies + shows only."""
        st, d = await self.call(client, "GET", "/sync/watchlist", app["id"], token)
        self._ok(st)
        if not isinstance(d, list):
            raise ProviderError("down", st)
        rows = []
        for e in d[:LIST_MAX * 2]:
            if not isinstance(e, dict):
                continue
            t = e.get("type")
            o = e.get("movie") if t == "movie" else e.get("show") if t == "show" else None
            ids = o.get("ids") if isinstance(o, dict) else None
            tid = _int(ids.get("tmdb")) if isinstance(ids, dict) else None
            if tid:
                rows.append((str(e.get("listed_at") or ""), "movie" if t == "movie" else "series", tid))
        rows.sort(key=lambda r: r[0], reverse=True)
        out, seen = [], set()
        for _, k, tid in rows:
            if (k, tid) not in seen:
                seen.add((k, tid))
                out.append((k, tid))
        return out[:LIST_MAX]

    async def watch_set(self, client, app, token, obj, on: bool):
        k = "movies" if "movie" in obj else "shows"
        body = {k: [next(iter(obj.values()))]}
        st, _ = await self.call(client, "POST", "/sync/watchlist" if on else "/sync/watchlist/remove", app["id"],
                                token, body)
        self._ok(st)


PROVIDERS = {"trakt": Trakt}
