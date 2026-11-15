"""Channel list + groups from Dispatcharr, cached in SQLite (TTL, stale-while-error)
and in memory (parsed once per refresh; find() is a dict lookup). Stale data
is served at once while a background task refreshes it."""
import asyncio
import json
import logging
import time

TTL = 300
KEY = "channels.v2"
log = logging.getLogger("zapp.channels")


class Channels:
    def __init__(self, dc, conn):
        self.dc = dc
        self.conn = conn
        self.lock = asyncio.Lock()
        self.by_id = {}
        self.data = None  # parsed cache, valid until self.fetched + TTL
        self.fetched = 0.0
        self.task = None

    def _load(self):
        row = self.conn.execute("SELECT value, fetched FROM cache WHERE key=?", (KEY,)).fetchone()
        return (json.loads(row[0]), row[1]) if row else (None, 0.0)

    async def _fetch(self):
        chans = await self.dc.get_json("/api/channels/channels/")
        groups = await self.dc.get_json("/api/channels/groups/")
        out = []
        for c in chans:
            out.append({
                "id": c["id"],
                "uuid": c["uuid"],
                "number": c.get("effective_channel_number", c.get("channel_number")),
                "name": c.get("effective_name") or c["name"],
                "group_id": c.get("effective_channel_group_id", c.get("channel_group_id")),
                "logo_id": c.get("effective_logo_id", c.get("logo_id")),
                "tvg_id": c.get("effective_tvg_id", c.get("tvg_id")),
            })
        out.sort(key=lambda c: (c["number"] is None, c["number"] or 0, c["name"]))
        used = {c["group_id"] for c in out}
        grp = sorted(
            ({"id": g["id"], "name": g["name"]} for g in groups if g["id"] in used),
            key=lambda g: g["name"].lower(),
        )
        return {"channels": out, "groups": grp}

    def _set(self, data, fetched):
        self.data, self.fetched = data, fetched
        self.by_id = {c["id"]: c for c in data["channels"]}

    async def _refresh(self):
        try:
            data = await self._fetch()
            now = time.time()
            self.conn.execute(
                "INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                (KEY, json.dumps(data), now),
            )
            self.conn.commit()
            self._set(data, now)
        except Exception:
            if self.data is None:
                raise
            self.fetched = time.time() - TTL + 30  # stale: retry in 30 s, not every call

    async def refresh(self):
        """Fetch now (Dispatcharr changed, dwatch.py)."""
        async with self.lock:
            await self._refresh()

    async def _background(self):
        async with self.lock:
            if time.time() - self.fetched > TTL:
                await self._refresh()

    async def get(self):
        if self.data is not None:
            # Stale-while-revalidate: answer now, refresh in the background
            if time.time() - self.fetched > TTL and (self.task is None or self.task.done()):
                self.task = asyncio.create_task(self._background())
            return self.data
        async with self.lock:
            if self.data is None:
                data, fetched = self._load()
                if data is not None:
                    self._set(data, fetched)
            if self.data is None or time.time() - self.fetched > TTL:
                await self._refresh()
            return self.data

    async def find(self, cid: int):
        if cid not in self.by_id:  # hot path (every segment) stays a dict lookup
            try:
                await self.get()
            except Exception as e:
                log.debug("channel refresh on miss %s: %s", cid, type(e).__name__)
        return self.by_id.get(cid)
