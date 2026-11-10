"""Channel list + groups from Dispatcharr, cached in SQLite (TTL, stale-while-error)."""
import asyncio
import json
import time

TTL = 300
KEY = "channels.v2"


class Channels:
    def __init__(self, dc, conn):
        self.dc = dc
        self.conn = conn
        self.lock = asyncio.Lock()
        self.by_id = {}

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

    async def get(self):
        async with self.lock:
            data, fetched = self._load()
            if data is None or time.time() - fetched > TTL:
                try:
                    data = await self._fetch()
                    self.conn.execute(
                        "INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                        (KEY, json.dumps(data), time.time()),
                    )
                    self.conn.commit()
                except Exception:
                    if data is None:
                        raise
            self.by_id = {c["id"]: c for c in data["channels"]}
            return data

    async def find(self, cid: int):
        if cid not in self.by_id:
            await self.get()
        return self.by_id.get(cid)
