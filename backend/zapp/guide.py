"""EPG window from Dispatcharr's grid endpoint, mapped to channel ids.
Cached in memory + SQLite. Stale-while-revalidate: after 10 min the cached
guide is still served at once while a background task refreshes it.
Fetches -1 h..+26 h once; requests inside that span are trimmed from the cache, and
each trimmed window is encoded + gzipped once per minute (Body).
Later days (dev58 day pills): one Dispatcharr fetch per asked range, kept in memory only (LRU,
30 min TTL, stale served on error), one fetch at a time, never written to SQLite.
dev91 (S7) per-source EPG time offset: Settings key epgOffsets {EPG source id: minutes}. self.data / chunks stay
as Dispatcharr sent them; view() shifts a channel's programmes by its EPG source's offset ONCE per data object
and offsets version (cached), so every /api/guide body (grid, now/next, TV) and /api/reminders (chan_off) see
the same times. No offsets set: view() is the data itself, no extra work or request. With offsets set the fetch
range grows by the largest offset (the shifted window stays covered) and one /api/epg/epgdata/ map
(EPG data id -> source) is read, cached SRC_TTL.
dev133: grid programmes are filed under the linked EPG entry's tvg_id (Dispatcharr's own link), not the channel's
tvg_id (blank on most channels). The same /api/epg/epgdata/ read gives {EPG data id: tvg_id}; it is read on the fetch
path only (in parallel with the grid request, cached SRC_TTL, read again after refresh()), never on guide open.
"""
import asyncio
import datetime as dt
import json
import logging
import time

from . import db as dbm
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
OFF_MAX = 720  # dev91: EPG offset minutes, -720..+720 (settings.fix_offsets)
STEP = 5  # dev107: Today body window step, minutes (was 1)
MEMO = 16  # dev107: Today bodies kept (LRU, was a dict dropped whole past 16)
SRC_TTL = 6 * 3600  # EPG data id -> source map, read again after this (or on refresh: EPG changed)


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


def _parse(d, chans, tvg_of=None):
    """{channel id str: programmes}. Grid programmes carry the tvg_id of their EPG entry (dummy / custom ones the
    channel uuid). dev133: a channel matches by its linked EPG entry's tvg_id first (tvg_of: {EPG data id: tvg_id}),
    then its own tvg_id, uuid, id. Empty keys never match (a null-keyed programme is nobody's)."""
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
        progs = None
        for k in ((tvg_of.get(c.get("epg")) if tvg_of else None), c.get("tvg_id"), c.get("uuid"), str(c["id"])):
            if k and (progs := by_tvg.get(k)):
                break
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


def _plus(s: str, sec: int) -> str:
    return _iso(dt.datetime.fromisoformat(s[:-1] + "+00:00") + dt.timedelta(seconds=sec))


def shift(data, cid_off):
    """data with each channel in cid_off ({channel id str: minutes}) moved by its minutes; others shared as is.
    Times are UTC instants, so a DST change day is plain arithmetic (the browser's local clock does the rest).
    Programme times repeat a lot (hour / half hour starts): each distinct (time, offset) is converted once."""
    if not cid_off:
        return data
    out = dict(data)
    memo = {}
    iso = dt.datetime.fromisoformat
    for cid, m in cid_off.items():
        progs = data.get(cid)
        if not progs or not m:
            continue
        d = dt.timedelta(minutes=m)
        mm = memo.setdefault(m, {})

        def mv(t):
            r = mm.get(t)
            if r is None:
                r = mm[t] = (iso(t[:-1]) + d).isoformat() + "Z"  # naive UTC: "YYYY-MM-DDTHH:MM:SS" + Z
            return r

        out[cid] = [{**p, "start": mv(p["start"]), "end": mv(p["end"])} for p in progs]
    return out


def chan_offsets(chans, src_of, offsets):
    """{channel id str: minutes} for channels whose EPG source has a non-zero offset. chans: channel rows (epg =
    Dispatcharr EPG data id), src_of: {EPG data id: source id}, offsets: {source id str: minutes}."""
    if not offsets or not src_of:
        return {}
    out = {}
    for c in chans:
        m = offsets.get(str(src_of.get(c.get("epg"))))
        if m:
            out[str(c["id"])] = m
    return out


def _window(data, lo, hi, only=None):
    """Programmes overlapping lo..hi; only: channel ids (str) a kid profile may see, None = all.
    dev107: no descriptions in the grid body (about half its bytes; TV parse + memory): the UI reads one
    channel's on select (Guide.descs, /api/guide/desc)."""
    res = {}
    for cid, progs in data.items():
        if only is not None and cid not in only:
            continue
        keep = [{"title": p["title"], "start": p["start"], "end": p["end"]} for p in progs if p["end"] > lo and p["start"] < hi]
        if keep:
            res[cid] = keep
    return Body({"start": lo, "end": hi, "channels": res})


def body_window(now: dt.datetime, hours: int):
    """dev107: (lo, hi) of the Today body: STEP minute steps (one encode + gzip per step, more 304s), wide
    enough for any minute in the step (now-1 h..now+hours); the UI trims it to its own minute (guidetrim.js)."""
    b = now.replace(second=0, microsecond=0)
    b -= dt.timedelta(minutes=b.minute % STEP)
    return _iso(b - dt.timedelta(hours=1)), _iso(b + dt.timedelta(hours=hours, minutes=STEP))


def pad_of(offs) -> int:
    """Largest offset in minutes (the extra fetch range on each side), 0 = none."""
    return max((abs(v) for v in offs.values()), default=0) if offs else 0


class Guide:
    def __init__(self, dc, channels, conn):
        self.dc = dc
        self.channels = channels
        self.conn = conn
        self.lock = asyncio.Lock()
        self.data = None
        self.fetched = 0.0
        self.task = None
        self.memo = Lru(MEMO)  # (hours, lo, only) -> (data, Body)
        self.fails = 0  # failed fetches in a row (retry_in)
        self.next_try = 0.0  # no fetch before this (after a failure)
        self.span = ("", "")  # (lo, hi) the base data covers
        self.chunks = Lru(8)  # (lo, hi) -> (data, fetched): later days, memory only
        self.cbodies = Lru(16)  # (lo, hi, only) -> (data, Body)
        self.clock = asyncio.Lock()  # one Dispatcharr chunk fetch at a time (parallel EPG asks hurt)
        self.cfail = {}  # (lo, hi) -> no retry before (time)
        self.offsets = {}  # dev91: {EPG source id str: minutes}, non-zero only (settings epgOffsets)
        self.over = 0  # offsets version: bumps on every change (view / chan_off caches)
        self.src_of = None  # {EPG data id: source id}, read only while an offset is set
        self.tvg_of = None  # dev133: {EPG data id: tvg_id} (same read; the grid's programme key), None = not read yet
        self.src_at = 0.0
        self.slock = asyncio.Lock()
        self.stask = None  # background source map read
        self.views = Lru(10)  # id(data) -> (data, chan_off dict, shifted): base + 8 chunks + 1
        self.coff = (None, -1, None, {})  # (channels data, over, src map, {channel id: minutes})

    def set_offsets(self, offs):
        """New epgOffsets (already clean). Caches drop at once; the base data is refetched in the background
        when the fetch range must grow (stale served meanwhile, shifted by the new offsets)."""
        offs = {str(k): int(v) for k, v in (offs or {}).items() if v}
        if offs == self.offsets:
            return
        grow = pad_of(offs) > pad_of(self.offsets)
        self.offsets = offs
        self.over += 1
        self.memo.clear()
        self.cbodies.clear()
        self.views.clear()
        if grow:
            self.chunks.clear()  # later days fetched again with the wider range
            if self.data is not None:
                self.fetched = min(self.fetched, time.time() - TTL - 1)  # background refresh, never blocking
        if offs and self.src_of is None and (self.stask is None or self.stask.done()):
            try:
                self.stask = asyncio.get_running_loop().create_task(self._read_src())  # warm: guide open stays quick
            except RuntimeError:
                pass  # no loop (tests): read on first use

    async def _read_src(self):
        async with self.slock:
            if self.src_of is not None and time.time() - self.src_at <= SRC_TTL:
                return  # read while we waited
            try:
                rows = await self.dc.get_json("/api/epg/epgdata/")
                rows = [r for r in rows if isinstance(r, dict) and "id" in r] if isinstance(rows, list) else []
                self.src_of = {r["id"]: r.get("epg_source") for r in rows}
                self.tvg_of = {r["id"]: r["tvg_id"] for r in rows if isinstance(r.get("tvg_id"), str) and r["tvg_id"]}
                self.src_at = time.time()
            except Exception as e:
                log.warning("EPG source map read failed: %s", e)
                self.src_at = time.time() - SRC_TTL + 60  # retry in a minute

    async def _srcmap(self):
        """{EPG data id: EPG source id}; only while an offset is set. First read awaited (one at a time), later
        ones in the background (old map served). A failed read keeps the old map (or none: no shift)."""
        if not self.offsets:
            return None
        if self.src_of is None:
            await self._read_src()
        elif time.time() - self.src_at > SRC_TTL and (self.stask is None or self.stask.done()):
            self.stask = asyncio.create_task(self._read_src())
        return self.src_of

    async def _tvgmap(self):
        """dev133: {EPG data id: tvg_id} for _parse, or None (read failed: channel tvg_id / uuid / id only). Fetch path
        only; a fresh map costs nothing, a stale one is one read (in parallel with the grid request)."""
        if self.tvg_of is None or time.time() - self.src_at > SRC_TTL:
            await self._read_src()
        return self.tvg_of

    def gid(self, c) -> str:
        """dev133: a channel's guide id: its linked EPG entry's tvg_id (what Dispatcharr matches programmes, series
        rules and recordings by), else its own tvg_id, else "". Map in memory only (no request)."""
        t = self.tvg_of.get(c.get("epg")) if self.tvg_of and c.get("epg") is not None else None
        t = t or c.get("tvg_id")
        return t.strip() if isinstance(t, str) else ""

    async def agid(self, c) -> str:
        """gid(), reading the map first when it was never read (a series rule / record right after start)."""
        if self.tvg_of is None and c.get("epg") is not None:
            await self._tvgmap()
        return self.gid(c)

    async def chan_off(self):
        """{channel id str: minutes} of channels with a non-zero offset ({} when none: no work). The same dict
        object while channels, offsets and the source map stay (view() caches on it)."""
        if not self.offsets:
            return {}
        src = await self._srcmap()
        chans = await self.channels.get()
        key = (chans, self.over, src)
        hit = self.coff
        if hit[0] is chans and hit[1] == self.over and hit[2] is src:
            return hit[3]
        m = chan_offsets(chans["channels"], src, self.offsets)
        self.coff = (*key, m)
        return m

    async def view(self, data):
        """data shifted by the offsets, once per data object and channel offsets (cached)."""
        if not self.offsets or not data:
            return data
        cid_off = await self.chan_off()
        if not cid_off:
            return data
        k = id(data)
        hit = self.views.get(k)
        if hit and hit[0] is data and hit[1] is cid_off:
            return hit[2]
        v = await asyncio.to_thread(shift, data, cid_off)
        self.views.put(k, (data, cid_off, v))
        return v

    async def _fetch_range(self, lo: str, hi: str):
        pad = pad_of(self.offsets)  # shifted programmes must still cover lo..hi
        if pad:
            lo, hi = _plus(lo, -pad * 60), _plus(hi, pad * 60)
        tm = asyncio.ensure_future(self._tvgmap())  # dev133: in parallel with the grid request (never raises)
        r = await self.dc.get("/api/epg/grid/", params={"start": lo, "end": hi}, timeout=120)
        r.raise_for_status()
        chans = (await self.channels.get())["channels"]
        tvg_of = await tm
        # Big JSON: parse and map off the event loop (segments keep flowing)
        return await asyncio.to_thread(lambda: _parse(r.json(), chans, tvg_of))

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
        await dbm.write_off(self.conn, "INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                            (KEY, raw, now))  # dev108: worker thread, own connection
        old = self.data
        self.data, self.fetched = data, now
        self.memo.clear()
        if old is not None:
            self.views.pop(id(old), None)  # dev107: the old data's shifted copy is not kept alive
        self.span = self._next_span
        if self.offsets:
            try:
                await self.view(data)  # dev91: shift once here, not on the next guide open
            except Exception as e:
                log.warning("guide offset view failed: %s", e)

    async def refresh(self):
        """Fetch now (channels or EPG changed on Dispatcharr, dwatch.py); errors raise to the caller."""
        self.src_at = 0.0  # EPG links / sources may have changed: map read again with this fetch (dev133: first)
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
        base = await self._get_data()
        data = await self.view(base)
        # dev107: window in STEP minute steps: one encode + gzip per step, shared by all clients
        lo, hi = body_window(dt.datetime.now(dt.timezone.utc), hours)
        k = (hours, lo, only)
        hit = self.memo.get(k)
        if hit and hit[0] is data:
            return hit[1]
        b = await asyncio.to_thread(_window, data, lo, hi, only)
        if self.data is base:
            self.memo.put(k, (data, b))
        return b

    async def descs(self, cid: str, at: str, only=None) -> dict:
        """dev107: {start: description} of channel cid's programmes (non-empty only) in the data that holds the
        programme starting at `at` (guide times, offsets applied): the base data, else a later-day chunk in
        memory. No fetch: {} when nothing in memory has it. only: a kid profile's channel ids."""
        if only is not None and cid not in only:
            return {}
        cands = [self.data] if self.data else []
        cands += [v[0] for v in list(self.chunks.values())]
        for d in cands:
            v = await self.view(d)
            progs = v.get(cid) if v else None
            if progs and any(p["start"] == at for p in progs):
                return {p["start"]: p["description"] for p in progs if p.get("description")}
        return {}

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
        data = await self.view(data)
        k = (lo, hi, only)
        hit = self.cbodies.get(k)
        if hit and hit[0] is data:
            return hit[1]
        b = await asyncio.to_thread(_window, data, lo, hi, only)
        self.cbodies.put(k, (data, b))
        return b

    async def mem(self):
        """dev141: the base data in memory as the guide shows it (offsets applied), or None. Never fetches and never
        reads the source map: with an offset set but the map not read yet, only an already shifted copy serves."""
        data = self.data
        if not data:
            return None
        if not self.offsets:
            return data
        if self.src_of is None:
            hit = self.views.get(id(data))
            return hit[2] if hit and hit[0] is data else None
        return await self.view(data)

    async def now_prog(self, cid: int, t: float):
        """dev97: the programme on air at t on channel cid (guide times, offsets applied) from the data in memory, or
        None (no fetch: the live Record falls back to one hour)."""
        data = self.data
        if not data:
            return None
        v = await self.view(data)
        at = _iso(dt.datetime.fromtimestamp(t, dt.timezone.utc))
        for p in v.get(str(cid)) or ():
            if p["start"] <= at < p["end"]:
                return p
        return None

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
