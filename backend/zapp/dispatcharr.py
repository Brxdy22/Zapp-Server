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


class Dispatcharr:
    def __init__(self, url: str, user: str, password: str):
        self._user = user
        self._pass = password
        self._access = None
        self._refresh = None
        self._exp = 0.0
        self._lock = asyncio.Lock()
        self.http = httpx.AsyncClient(base_url=url, timeout=httpx.Timeout(30, connect=10))

    async def close(self):
        await self.http.aclose()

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
