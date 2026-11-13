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
        r.raise_for_status()
        data = r.json()
        self._access, self._refresh = data["access"], data["refresh"]
        self._exp = _jwt_exp(self._access)

    async def _renew(self):
        if self._refresh:
            r = await self.http.post("/api/accounts/token/refresh/", json={"refresh": self._refresh})
            if r.status_code == 200:
                data = r.json()
                self._access = data["access"]
                self._refresh = data.get("refresh", self._refresh)
                self._exp = _jwt_exp(self._access)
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

    async def get_json(self, path: str, **kw):
        r = await self.get(path, **kw)
        r.raise_for_status()
        return r.json()

    async def open_stream(self, path: str, headers: dict | None = None) -> httpx.Response:
        """Streaming GET with auth (caller must aclose)."""
        tok = await self.token()
        req = self.http.build_request("GET", path, headers={**(headers or {}), "Authorization": f"Bearer {tok}"})
        return await self.http.send(req, stream=True)
