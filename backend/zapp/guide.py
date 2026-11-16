"""EPG window from Dispatcharr's grid endpoint, mapped to channel ids.
Cached in memory + SQLite. Stale-while-revalidate: after 10 min the cached
guide is still served at once while a background task refreshes it.
Fetches 24 h once; requests for fewer hours are trimmed from the cache, and
each trimmed window is encoded + gzipped once per minute (Body).
"""
import asyncio
import datetime as dt
import json
import logging
import time

from .body import Body

TTL = 600
HARD = 6 * 3600  # older than this: refresh before answering (data covers -1 h..+24 h)
KEY = "guide"
DESC = 400


def _iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


log = logging.getLogger(__name__)


def utc(s):
    """A programme time as "YYYY-MM-DDTHH:MM:SSZ" (UTC) or None. Dispatcharr sends ISO 8601; any offset is
    applied, a time without one is UTC (XMLTV pitfall: read as local it shifts or drops programmes), "Z" and
    fractions are fine. One format keeps the window's string compares and the browser's Date parse right."""
    if not isinstance(s, str) or not s:
        return None
    try:
        t = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return _iso(t.astimezone(dt.timezone.utc))


def retry_in(fails: int) -> float:
    """Seconds before the next EPG fetch after `fails` failed ones in a row: 60 s, doubling, at most 15 min
    (a dead Dispatcharr EPG never turns into a request per guide load)."""
    return min(60.0 * 2 ** max(0, fails - 1), 900.0)


def _parse(d, chans):
    by_tvg = {}
    for p in d.get("data", []):
        st, en = utc(p.get("start_time")), utc(p.get("end_time"))
        if not st or not en or en <= st:
            continue
        desc = p.get("description") or ""
        if len(desc) > DESC:
            desc = desc[: DESC - 1].rstrip() + "…"
        by_tvg.setdefault(p.get("tvg_id"), []).append(
            {"title": p.get("title") or "", "start": st, "end": en, "description": desc}
        )
    out = {}
    for c in chans:
        progs = by_tvg.get(c.get("tvg_id")) or by_tvg.get(c["uuid"]) or by_tvg.get(str(c["id"]))
        if progs:
            out[str(c["id"])] = sorted(progs, key=lambda p: p["start"])
    return out


def _window(data, lo, hi):
    res = {}
    for cid, progs in data.items():
        keep = [p for p in progs if p["end"] > lo and p["start"] < hi]
        if keep:
            res[cid] = keep
    return Body({"start": lo, "end": hi, "channels": res})


class Guide:
    def __init__(self, dc, channels, conn):
        self.dc = dc
        self.channels = channels
        self.conn = conn
        self.lock = asyncio.Lock()
        self.data = None
        self.fetched = 0.0
        self.task = None
        self.memo = {}  # (hours, lo) -> (data, Body)
        self.fails = 0  # failed fetches in a row (retry_in)
        self.next_try = 0.0  # no fetch before this (after a failure)

    async def _fetch(self):
        now = dt.datetime.now(dt.timezone.utc)
        r = await self.dc.get(
            "/api/epg/grid/",
            params={"start": _iso(now - dt.timedelta(hours=1)), "end": _iso(now + dt.timedelta(hours=24))},
            timeout=120,
        )
        r.raise_for_status()
        chans = (await self.channels.get())["channels"]
        # Big JSON: parse and map off the event loop (segments keep flowing)
        return await asyncio.to_thread(lambda: _parse(r.json(), chans))

    async def _refresh(self):
        try:
            data = await self._fetch()
        except Exception:
            self.fails += 1
            self.next_try = time.time() + retry_in(self.fails)
            raise
        self.fails, self.next_try = 0, 0.0
        now = time.time()
        raw = await asyncio.to_thread(json.dumps, data)
        self.conn.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)", (KEY, raw, now))
        self.conn.commit()
        self.data, self.fetched, self.memo = data, now, {}

    async def refresh(self):
        """Fetch now (channels or EPG changed on Dispatcharr, dwatch.py); errors raise to the caller."""
        async with self.lock:
            await self._refresh()

    async def _background(self):
        try:
            async with self.lock:
                if time.time() - self.fetched > TTL:
                    await self._refresh()
        except Exception as e:
            log.warning("guide refresh failed: %s", e)
            self.fetched = time.time() - TTL + retry_in(self.fails)  # stale: retry later, backing off

    async def _get_data(self):
        if self.data is None or time.time() - self.fetched > HARD:
            async with self.lock:
                if self.data is None:
                    row = self.conn.execute("SELECT value, fetched FROM cache WHERE key=?", (KEY,)).fetchone()
                    if row:
                        self.data, self.fetched = await asyncio.to_thread(json.loads, row[0]), row[1]
                if self.data is None and time.time() < self.next_try:
                    raise RuntimeError("guide fetch backing off")  # no guide yet, Dispatcharr just failed
                if self.data is None or time.time() - self.fetched > HARD:
                    try:
                        await self._refresh()
                    except Exception:
                        if self.data is None:
                            raise
                        self.fetched = time.time() - TTL + retry_in(self.fails)
        if time.time() - self.fetched > TTL and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self._background())
        return self.data

    async def body(self, hours: int) -> Body:
        data = await self._get_data()
        # Window to the minute: one encode + gzip per minute, shared by all clients
        now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
        lo, hi = _iso(now - dt.timedelta(hours=1)), _iso(now + dt.timedelta(hours=hours))
        hit = self.memo.get((hours, lo))
        if hit and hit[0] is data:
            return hit[1]
        b = await asyncio.to_thread(_window, data, lo, hi)
        if self.data is data:
            if len(self.memo) > 8:
                self.memo = {}
            self.memo[(hours, lo)] = (data, b)
        return b

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
