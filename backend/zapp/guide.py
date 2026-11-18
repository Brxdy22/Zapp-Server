"""EPG window from Dispatcharr's grid endpoint, mapped to channel ids.
Cached in memory + SQLite. Stale-while-revalidate: after 10 min the cached
guide is still served at once while a background task refreshes it.
Fetches -1 h..+26 h once; requests inside that span are trimmed from the cache, and
each trimmed window is encoded + gzipped once per minute (Body).
Later days (dev58 day pills): one Dispatcharr fetch per asked range, kept in memory only (LRU,
30 min TTL, stale served on error), one fetch at a time, never written to SQLite.
"""
import asyncio
import datetime as dt
import json
import logging
import time

from .body import Body, Lru

TTL = 600
HARD = 6 * 3600  # older than this: refresh before answering (data covers -1 h..+26 h)
KEY = "guide"
DESC = 400
AHEAD = 26  # hours of base data ahead (a whole local day, 25 h on DST days, plus the 1 h back)
MAX_H = 26  # most hours one request may ask
BACK_H = 26  # a chunk may start this far back (today's local midnight)
DAYS = 8  # a chunk must end within now + DAYS days
CHUNK_TTL = 1800
ALIGN = 15  # chunk start minutes step (half / quarter hour time zones)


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


def chunk_window(start, hours, now: dt.datetime):
    """(lo, hi) ISO strings of a day chunk asked as ?start=<UTC ISO>&hours=N, or ValueError. start on a
    15 min step (local midnight of half-hour zones), N 1..26 (DST days are 23 / 25 h), from now-26 h
    (today's start) up to now+8 days at the end."""
    lo = utc(start)
    if lo is None:
        raise ValueError("bad start")
    h = int(hours)
    if not 1 <= h <= MAX_H:
        raise ValueError("bad hours")
    t = dt.datetime.fromisoformat(lo.replace("Z", "+00:00"))
    if t.minute % ALIGN or t.second:
        raise ValueError("start not aligned")
    e = t + dt.timedelta(hours=h)
    if t < now - dt.timedelta(hours=BACK_H) or e > now + dt.timedelta(days=DAYS):
        raise ValueError("out of range")
    return lo, _iso(e)


def _window(data, lo, hi, only=None):
    """Programmes overlapping lo..hi; only: channel ids (str) a kid profile may see, None = all."""
    res = {}
    for cid, progs in data.items():
        if only is not None and cid not in only:
            continue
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
        self.span = ("", "")  # (lo, hi) the base data covers
        self.chunks = Lru(8)  # (lo, hi) -> (data, fetched): later days, memory only
        self.cbodies = Lru(16)  # (lo, hi, only) -> (data, Body)
        self.clock = asyncio.Lock()  # one Dispatcharr chunk fetch at a time (parallel EPG asks hurt)
        self.cfail = {}  # (lo, hi) -> no retry before (time)

    async def _fetch_range(self, lo: str, hi: str):
        r = await self.dc.get("/api/epg/grid/", params={"start": lo, "end": hi}, timeout=120)
        r.raise_for_status()
        chans = (await self.channels.get())["channels"]
        # Big JSON: parse and map off the event loop (segments keep flowing)
        return await asyncio.to_thread(lambda: _parse(r.json(), chans))

    async def _fetch(self):
        now = dt.datetime.now(dt.timezone.utc)
        lo, hi = _iso(now - dt.timedelta(hours=1)), _iso(now + dt.timedelta(hours=AHEAD))
        data = await self._fetch_range(lo, hi)
        self._next_span = (lo, hi)
        return data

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
        self.span = self._next_span

    async def refresh(self):
        """Fetch now (channels or EPG changed on Dispatcharr, dwatch.py); errors raise to the caller."""
        async with self.lock:
            await self._refresh()
        self.chunks.clear()  # Dispatcharr EPG changed: later days fetched again on ask
        self.cbodies.clear()
        self.cfail = {}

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
                        f = dt.datetime.fromtimestamp(row[1], dt.timezone.utc)  # older rows hold 24 h
                        self.span = (_iso(f - dt.timedelta(hours=1)), _iso(f + dt.timedelta(hours=24)))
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

    async def body(self, hours: int, only=None) -> Body:
        """now-1 h..now+hours. only: a kid profile's channel ids (frozenset of str), None = all."""
        data = await self._get_data()
        # Window to the minute: one encode + gzip per minute, shared by all clients
        now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
        lo, hi = _iso(now - dt.timedelta(hours=1)), _iso(now + dt.timedelta(hours=hours))
        k = (hours, lo, only)
        hit = self.memo.get(k)
        if hit and hit[0] is data:
            return hit[1]
        b = await asyncio.to_thread(_window, data, lo, hi, only)
        if self.data is data:
            if len(self.memo) > 16:
                self.memo = {}
            self.memo[k] = (data, b)
        return b

    async def _chunk(self, lo: str, hi: str):
        """Programmes for lo..hi from Dispatcharr, cached in memory (30 min, stale kept on error)."""
        k = (lo, hi)
        hit = self.chunks.get(k)
        if hit and time.time() - hit[1] < CHUNK_TTL:
            return hit[0]
        async with self.clock:
            hit = self.chunks.get(k)  # filled while we waited
            if hit and time.time() - hit[1] < CHUNK_TTL:
                return hit[0]
            if time.time() < self.cfail.get(k, 0):
                if hit:
                    return hit[0]
                raise RuntimeError("guide chunk backing off")
            try:
                data = await self._fetch_range(lo, hi)
            except Exception:
                self.cfail[k] = time.time() + 60
                if len(self.cfail) > 32:
                    self.cfail = {k: self.cfail[k]}
                if hit:
                    return hit[0]
                raise
            self.cfail.pop(k, None)
            self.chunks.put(k, (data, time.time()))
            return data

    async def range_body(self, lo: str, hi: str, only=None) -> Body:
        """A chunk (chunk_window): trimmed from the base data when it covers lo..hi, else fetched."""
        base = await self._get_data()
        data = base if self.span[0] and self.span[0] <= lo and hi <= self.span[1] else await self._chunk(lo, hi)
        k = (lo, hi, only)
        hit = self.cbodies.get(k)
        if hit and hit[0] is data:
            return hit[1]
        b = await asyncio.to_thread(_window, data, lo, hi, only)
        self.cbodies.put(k, (data, b))
        return b

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
