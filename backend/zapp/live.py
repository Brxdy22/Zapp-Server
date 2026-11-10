"""Live playback via Dispatcharr's native HLS output.

One Dispatcharr HLS session per channel, shared by all browser tabs, so one
upstream connection per channel. Dispatcharr's reaper ends the session once
polls stop; we drop our token after IDLE seconds so the next play re-opens.
"""
import asyncio
import time

IDLE = 30


class Live:
    def __init__(self, dc):
        self.dc = dc
        self.sessions = {}  # channel uuid -> [token, last_used]
        self.locks = {}

    async def _open(self, uuid: str) -> str | None:
        r = await self.dc.get(
            f"/proxy/ts/stream/{uuid}", params={"output_format": "hls"}, follow_redirects=False
        )
        loc = r.headers.get("location", "")
        if r.status_code in (301, 302, 303, 307) and "/proxy/hls/" in loc:
            return loc.split("/proxy/hls/", 1)[1].split("/", 1)[0]
        return None

    async def token(self, uuid: str, renew: bool = False) -> str | None:
        lock = self.locks.setdefault(uuid, asyncio.Lock())
        async with lock:
            s = self.sessions.get(uuid)
            if s and not renew and time.time() - s[1] < IDLE:
                s[1] = time.time()
                return s[0]
            tok = await self._open(uuid)
            if tok:
                self.sessions[uuid] = [tok, time.time()]
            else:
                self.sessions.pop(uuid, None)
            return tok

    async def playlist(self, uuid: str):
        """Returns (status, body)."""
        for renew in (False, True):
            tok = await self.token(uuid, renew=renew)
            if not tok:
                return 502, b""
            r = await self.dc.get(f"/proxy/hls/{tok}/index.m3u8")
            if r.status_code == 200:
                return 200, r.content
            if r.status_code == 404:  # temporarily stale; player retries
                return 404, b""
        return 502, b""

    async def segment(self, uuid: str, seq: int):
        s = self.sessions.get(uuid)
        if not s:
            return None
        s[1] = time.time()
        r = await self.dc.open_stream(f"/proxy/hls/{s[0]}/{seq}.ts")
        if r.status_code != 200:
            await r.aclose()
            return None
        return r
