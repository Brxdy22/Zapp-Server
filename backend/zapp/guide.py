"""EPG window from Dispatcharr's grid endpoint, mapped to channel ids.
Cached in SQLite (refresh 10 min, stale-while-error). Fetches 24 h once;
requests for fewer hours are trimmed from the cache.
"""
import asyncio
import datetime as dt
import json
import time

TTL = 600
KEY = "guide"
DESC = 400


def _iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Guide:
    def __init__(self, dc, channels, conn):
        self.dc = dc
        self.channels = channels
        self.conn = conn
        self.lock = asyncio.Lock()

    async def _fetch(self):
        now = dt.datetime.now(dt.timezone.utc)
        d = await self.dc.get_json(
            "/api/epg/grid/",
            params={"start": _iso(now - dt.timedelta(hours=1)), "end": _iso(now + dt.timedelta(hours=24))},
            timeout=120,
        )
        by_tvg = {}
        for p in d.get("data", []):
            desc = p.get("description") or ""
            if len(desc) > DESC:
                desc = desc[: DESC - 1].rstrip() + "…"
            by_tvg.setdefault(p.get("tvg_id"), []).append(
                {"title": p.get("title") or "", "start": p["start_time"], "end": p["end_time"], "description": desc}
            )
        chans = (await self.channels.get())["channels"]
        out = {}
        for c in chans:
            progs = by_tvg.get(c.get("tvg_id")) or by_tvg.get(c["uuid"]) or by_tvg.get(str(c["id"]))
            if progs:
                out[str(c["id"])] = sorted(progs, key=lambda p: p["start"])
        return out

    async def get(self, hours: int):
        async with self.lock:
            row = self.conn.execute("SELECT value, fetched FROM cache WHERE key=?", (KEY,)).fetchone()
            data, fetched = (json.loads(row[0]), row[1]) if row else (None, 0.0)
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
        now = dt.datetime.now(dt.timezone.utc)
        lo, hi = _iso(now - dt.timedelta(hours=1)), _iso(now + dt.timedelta(hours=hours))
        res = {}
        for cid, progs in data.items():
            keep = [p for p in progs if p["end"] > lo and p["start"] < hi]
            if keep:
                res[cid] = keep
        return {"start": lo, "end": hi, "channels": res}
