"""Channel list + groups from Dispatcharr, cached in SQLite (TTL, stale-while-error)
and in memory (parsed once per refresh; find() is a dict lookup). Stale data
is served at once while a background task refreshes it."""
import asyncio
import json
import logging
import time

from .search import unaccent

TTL = 300
KEY = "channels.v2"
log = logging.getLogger("zapp.channels")


# Per-channel state keyed by Dispatcharr channel id (favourites, hidden): a channel deleted and made again gets
# a new id. chan_keys keeps every id's uuid + tvg_id, so a refresh moves the stale ids to the new channel.
KEYED = ("favourites", "hidden_channels")


def remap_ids(stale: dict, chans: list) -> dict:
    """stale: {old id: (uuid, tvg_id)} for ids no longer listed; chans: the new channel list.
    Returns {old id: new id}: same uuid first, else the one channel with that tvg_id (an ambiguous tvg_id maps
    nothing)."""
    by_uuid = {c.get("uuid"): c["id"] for c in chans if c.get("uuid")}
    by_tvg: dict = {}
    for c in chans:
        t = c.get("tvg_id")
        if t:
            by_tvg[t] = None if t in by_tvg else c["id"]
    out = {}
    for old, (uuid, tvg) in stale.items():
        new = by_uuid.get(uuid) or (by_tvg.get(tvg) if tvg else None)
        if new is not None and new != old:
            out[old] = new
    return out


def catchup(row: dict, c: dict):
    """Catch-up flags from the same channel list (no extra call). Kept only when on, so the payload stays lean
    while no provider sends archive (tv_archive=0 everywhere today)."""
    if c.get("is_catchup"):
        row["is_catchup"] = True
        try:
            days = int(c.get("catchup_days") or 0)
        except (TypeError, ValueError):
            days = 0
        if days > 0:
            row["catchup_days"] = days


def catchup_count(chans) -> dict:
    """Server tab: {"channels": N, "days": max catch-up days or 0}."""
    n = days = 0
    for c in chans:
        if c.get("is_catchup"):
            n += 1
            days = max(days, c.get("catchup_days") or 0)
    return {"channels": n, "days": days}


class Channels:
    def __init__(self, dc, conn):
        self.dc = dc
        self.conn = conn
        self.lock = asyncio.Lock()
        self.by_id = {}
        self.data = None  # parsed cache, valid until self.fetched + TTL
        self.fetched = 0.0
        self.task = None
        self.catchup = None  # {"channels": N, "days": max}, counted once per refresh (Server tab)
        self.on_remap = None  # main: hidden marks read again after a channel id moved

    def _load(self):
        row = self.conn.execute("SELECT value, fetched FROM cache WHERE key=?", (KEY,)).fetchone()
        return (json.loads(row[0]), row[1]) if row else (None, 0.0)

    async def _fetch(self):
        chans = await self.dc.get_json("/api/channels/channels/")
        groups = await self.dc.get_json("/api/channels/groups/")
        out = []
        for c in chans:
            row = {
                "id": c["id"],
                "uuid": c["uuid"],
                "number": c.get("effective_channel_number", c.get("channel_number")),
                "name": c.get("effective_name") or c["name"],
                "group_id": c.get("effective_channel_group_id", c.get("channel_group_id")),
                "logo_id": c.get("effective_logo_id", c.get("logo_id")),
                "tvg_id": c.get("effective_tvg_id", c.get("tvg_id")),
            }
            if c.get("is_adult"):
                row["adult"] = True  # Dispatcharr's adult flag: never in a kid profile (dev65); absent = not adult
            catchup(row, c)
            out.append(row)
        out.sort(key=lambda c: (c["number"] is None, c["number"] or 0, c["name"]))
        used = {c["group_id"] for c in out}
        grp = sorted(
            ({"id": g["id"], "name": g["name"]} for g in groups if g["id"] in used),
            key=lambda g: unaccent(g["name"]),  # accents ignored: "Émissions" with E
        )
        return {"channels": out, "groups": grp}

    def _remap(self, chans):
        """Move favourites (and hidden channels) of ids gone from Dispatcharr to their new id, then keep the keys."""
        c = self.conn
        ids = {ch["id"] for ch in chans}
        tables = [t for t in KEYED if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()]
        used = set()
        for t in tables:
            used |= {r[0] for r in c.execute(f"SELECT DISTINCT channel_id FROM {t}")}
        gone = used - ids
        if gone:
            stale = {r[0]: (r[1], r[2]) for r in c.execute("SELECT id, uuid, tvg_id FROM chan_keys")
                     if r[0] in gone}
            for old, new in remap_ids(stale, chans).items():
                for t in tables:  # OR IGNORE: already there under the new id -> the old row just goes
                    c.execute(f"UPDATE OR IGNORE {t} SET channel_id = ? WHERE channel_id = ?", (new, old))
                    c.execute(f"DELETE FROM {t} WHERE channel_id = ?", (old,))
                log.info("channel %s is now %s: its favourites / hidden marks moved", old, new)
                if self.on_remap:
                    self.on_remap()
        c.executemany("INSERT OR REPLACE INTO chan_keys (id, uuid, tvg_id) VALUES (?, ?, ?)",
                      [(ch["id"], ch.get("uuid"), ch.get("tvg_id")) for ch in chans])
        c.commit()

    def _set(self, data, fetched):
        self.data, self.fetched = data, fetched
        self.by_id = {c["id"]: c for c in data["channels"]}
        self.catchup = catchup_count(data["channels"])

    async def _refresh(self):
        try:
            data = await self._fetch()
            try:
                self._remap(data["channels"])
            except Exception:
                log.warning("channel id remap failed", exc_info=True)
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
