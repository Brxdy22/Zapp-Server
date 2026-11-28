"""Dispatcharr API client (reads, stopping zapp's own stream clients, App Data writes).
JWT login, refresh before expiry, re-login on 401."""
import asyncio
import base64
import json
import time

import httpx


def _jwt_exp(token: str) -> float:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except Exception:
        return time.time() + 60


class LoginError(Exception):
    """A user login Dispatcharr refused or could not answer. status: 401 wrong, 403 network policy,
    429 throttled (retry = seconds), 503 unreachable / odd answer. Never carries the password."""

    def __init__(self, status: int, retry: int = 0):
        super().__init__(status)
        self.status = status
        self.retry = retry


def _fwd(client_ip):
    """Real client IP for Dispatcharr's per-IP login throttle, network policy and logs. Dispatcharr believes
    these only from a trusted proxy peer (loopback / private by default), which Zapp next to it is."""
    if not client_ip or client_ip == "?":
        return {}
    return {"X-Real-IP": client_ip, "X-Forwarded-For": client_ip}


PROBE_EVERY = 5.0  # s between health probes while down
PROBE_TIMEOUT = 3.0


class _Track(httpx.AsyncBaseTransport):
    """Every upstream call passes here: transport error or 5xx marks it down, any other answer marks it up."""

    def __init__(self, owner, inner):
        self.owner = owner
        self.inner = inner

    async def handle_async_request(self, request):
        try:
            r = await self.inner.handle_async_request(request)
        except httpx.TransportError:
            if self.owner.down_since is None:
                self.owner.down_since = time.time()
            raise
        if r.status_code >= 500:
            if self.owner.down_since is None:
                self.owner.down_since = time.time()
        elif self.owner.down_since is not None:
            self.owner.down_since = None
        return r

    async def aclose(self):
        await self.inner.aclose()


class Dispatcharr:
    def __init__(self, url: str, user: str, password: str, transport=None):
        self._user = user
        self._pass = password
        self._access = None
        self._refresh = None
        self._exp = 0.0
        self._lock = asyncio.Lock()
        self.down_since = None  # epoch s of the first failed call, None = reachable
        self._probe_lock = asyncio.Lock()
        self._probed = 0.0
        # setup check (Server tab): URL + service login set, and the last service login outcome
        # (None = not tried yet, True = token ok, False = Dispatcharr refused the login)
        self.configured = bool(url and user and password)
        self.auth_ok = None
        self.http = httpx.AsyncClient(base_url=url, timeout=httpx.Timeout(30, connect=10),
                                      transport=_Track(self, transport or httpx.AsyncHTTPTransport()))

    async def close(self):
        await self.http.aclose()

    async def probe(self):
        """While down: one cheap GET / at most every PROBE_EVERY s; concurrent callers wait and reuse it."""
        async with self._probe_lock:
            if self.down_since is None or time.monotonic() - self._probed < PROBE_EVERY:
                return
            self._probed = time.monotonic()
            try:
                r = await self.http.get("/", timeout=PROBE_TIMEOUT)
                await r.aclose()
            except Exception:
                pass  # _Track has already kept/flipped the state

    async def _login(self):
        r = await self.http.post(
            "/api/accounts/token/", json={"username": self._user, "password": self._pass}
        )
        if r.status_code in (400, 401, 403):
            self.auth_ok = False
        r.raise_for_status()
        data = r.json()
        self._access, self._refresh = data["access"], data["refresh"]
        self._exp = _jwt_exp(self._access)
        self.auth_ok = True

    async def user_login(self, username: str, password: str, client_ip: str | None = None) -> dict:
        """Check a person's Dispatcharr login (web login page). -> {"uid", "username", "level"}; raises
        LoginError. Dispatcharr's tokens are used once for users/me/ and dropped: nothing is kept."""
        h = _fwd(client_ip)
        try:
            r = await self.http.post("/api/accounts/token/", json={"username": username, "password": password},
                                     headers=h, timeout=15)
        except httpx.HTTPError:
            raise LoginError(503) from None
        if r.status_code == 429:
            try:
                retry = int(float(r.headers.get("retry-after") or 60))
            except ValueError:
                retry = 60
            raise LoginError(429, max(1, min(retry, 3600)))
        if r.status_code in (400, 401):
            raise LoginError(401)
        if r.status_code == 403:
            raise LoginError(403)
        try:
            access = r.json()["access"] if r.status_code == 200 else None
        except (ValueError, KeyError, TypeError):
            access = None
        if not access:
            raise LoginError(503)
        user = {"uid": None, "username": username, "level": None}
        try:
            m = await self.http.get("/api/accounts/users/me/", headers={**h, "Authorization": f"Bearer {access}"},
                                    timeout=10)
            if m.status_code == 200:
                d = m.json()
                if isinstance(d.get("id"), int):
                    user["uid"] = d["id"]
                if isinstance(d.get("username"), str) and d["username"]:
                    user["username"] = d["username"]
                if isinstance(d.get("user_level"), int):
                    user["level"] = d["user_level"]
        except (httpx.HTTPError, ValueError, AttributeError):
            pass  # login itself was fine: keep the typed name
        return user

    async def user_lookup(self, uid: int):
        """A Dispatcharr user by id, with Zapp's service account: {"username", "level"}, None when deleted /
        disabled; raises on anything else (no admin right, down, odd answer) so the caller keeps its sessions.
        Reads the users list (admin only), not users/<id>/: "gone" must come from a list that answered, never
        from a 404 that could also mean "no such endpoint on this Dispatcharr version"."""
        r = await self.get("/api/accounts/users/")
        r.raise_for_status()
        rows = r.json()
        if isinstance(rows, dict):
            rows = rows.get("results")
        if not isinstance(rows, list) or not rows:
            raise ValueError("unexpected users list")
        for d in rows:
            if isinstance(d, dict) and d.get("id") == uid:
                if d.get("is_active") is False:
                    return None
                return {"username": d.get("username") if isinstance(d.get("username"), str) else None,
                        "level": d.get("user_level") if isinstance(d.get("user_level"), int) else None}
        return None

    async def _renew(self):
        if self._refresh:
            r = await self.http.post("/api/accounts/token/refresh/", json={"refresh": self._refresh})
            if r.status_code == 200:
                data = r.json()
                self._access = data["access"]
                self._refresh = data.get("refresh", self._refresh)
                self._exp = _jwt_exp(self._access)
                self.auth_ok = True
                return
        await self._login()

    async def token(self, force: bool = False) -> str:
        async with self._lock:
            if force or not self._access:
                await self._login()
            elif self._exp - time.time() < 60:
                await self._renew()
            return self._access

    async def _req(self, method: str, path: str, headers: dict | None = None, **kw) -> httpx.Response:
        """Request with auth; one re-login retry on 401."""
        for attempt in (0, 1):
            tok = await self.token(force=attempt == 1)
            r = await self.http.request(method, path, headers={**(headers or {}), "Authorization": f"Bearer {tok}"},
                                        **kw)
            if r.status_code != 401:
                return r
        return r

    async def get(self, path: str, **kw) -> httpx.Response:
        return await self._req("GET", path, **kw)

    async def post(self, path: str, **kw) -> httpx.Response:
        return await self._req("POST", path, **kw)

    async def put(self, path: str, **kw) -> httpx.Response:
        return await self._req("PUT", path, **kw)

    async def patch(self, path: str, **kw) -> httpx.Response:
        return await self._req("PATCH", path, **kw)

    async def delete(self, path: str, **kw) -> httpx.Response:
        return await self._req("DELETE", path, **kw)

    async def get_json(self, path: str, **kw):
        r = await self.get(path, **kw)
        r.raise_for_status()
        return r.json()

    async def open_stream(self, path: str, headers: dict | None = None) -> httpx.Response:
        """Streaming GET with auth (caller must aclose)."""
        tok = await self.token()
        req = self.http.build_request("GET", path, headers={**(headers or {}), "Authorization": f"Bearer {tok}"})
        return await self.http.send(req, stream=True)
