"""Channel list + groups from Dispatcharr, cached in SQLite (TTL, stale-while-error)
and in memory (parsed once per refresh; find() is a dict lookup). Stale data
is served at once while a background task refreshes it."""
import asyncio
import json
import logging
import time

from . import db as dbm
from .search import unaccent

TTL = 300
ORD = 3  # group-order version stamped on every saved list (bump when the order rule changes)
KEY = "channels.v2"  # the full list (channelProfile "all"); a picked profile caches under cache_key(pid)
PROFILES = "/api/channels/profiles/"
log = logging.getLogger("zapp.channels")


# Per-channel state keyed by Dispatcharr channel id (favourites, hidden): a channel deleted and made again gets
# a new id. chan_keys keeps every id's uuid + tvg_id, so a refresh moves the stale ids to the new channel.
KEYED = ("favourites", "hidden_channels")
# 0.6-dev77: group ids churn too (a group deleted and made again): hidden_groups and kid profiles' live groups
# follow the one group listed under the same name. Group names live in meta GKEYS ({id: name}, ids still listed or
# still used). Channel collections (chancolls.py, keyed by uuid): a channel made again has a new uuid; the stale
# uuid follows the one channel with its tvg_id (chan_keys keeps every old uuid's tvg_id).
GKEYS = "chan.gkeys"


def _gname(n) -> str:
    return " ".join(unaccent(str(n or "")).casefold().split())


def remap_groups(names: dict, groups: list) -> dict:
    """names: {old group id: name} of ids no longer listed; groups: the new [{id, name}]. -> {old: new}: the one
    group with the same name (case / accents / spaces ignored); a name two groups share maps nothing."""
    by: dict = {}
    for g in groups:
        k = _gname(g.get("name"))
        if k:
            by[k] = None if k in by else g["id"]
    out = {}
    for old, name in names.items():
        new = by.get(_gname(name))
        if new is not None and new != old:
            out[old] = new
    return out


def remap_uuids(gone: set, keys: dict, chans: list) -> dict:
    """gone: collection uuids no longer listed; keys: {uuid: tvg_id} (chan_keys). -> {old uuid: new uuid} of the
    one channel listed with that tvg_id (an ambiguous tvg_id maps nothing)."""
    by_tvg: dict = {}
    for c in chans:
        t = c.get("tvg_id")
        if t and c.get("uuid"):
            by_tvg[t] = None if t in by_tvg else c["uuid"]
    out = {}
    for u in gone:
        t = keys.get(u)
        new = by_tvg.get(t) if t else None
        if new is not None and new != u:
            out[u] = new
    return out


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


def cache_key(profile) -> str:
    """1.1: channelProfile "all" keeps the old key (same blob); a profile id gets its own, so a filtered list is never
    served for "all" (or the other way round) after a switch or a restart."""
    return KEY if profile == "all" else f"{KEY}.p{profile}"


def profile_ids(p) -> set | None:
    """Channel ids enabled in one Dispatcharr channel profile. Accepts both shapes: a plain id list (Dispatcharr
    today) or entries like {"channel_id"|"channel"|"id": n, "enabled": bool} (enabled false = out). None = unreadable."""
    raw = p.get("channels") if isinstance(p, dict) else None
    if not isinstance(raw, list):
        return None
    out = set()
    for e in raw:
        if type(e) is int:
            out.add(e)
        elif isinstance(e, dict):
            if e.get("enabled") is False:
                continue
            cid = next((e[k] for k in ("channel_id", "channel", "id") if type(e.get(k)) is int), None)
            if cid is not None:
                out.add(cid)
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
        self.on_remap = None  # main: hidden marks / collections / kid groups read again after an id moved
        self.on_logos = None  # main (dev134): Logos.warm(logo ids) after each load / refresh
        self.kids = None  # kids.Kids (main): kid profiles' live group ids follow a group made again (dev77)
        self.gkeys = None  # {group id: name} (meta GKEYS), loaded on the first refresh
        self.moved = {"groups": 0, "uuids": 0, "channels": 0}  # ids moved since start (Settings sync panel)
        self.profile = "all"  # 1.1 channelProfile: "all" or a Dispatcharr channel profile id (set by main)
        self.all_ids = set()  # ids of the full Dispatcharr list (a filtered-out id is not a gone id)
        self.outside = {}  # {id: row} of channels the profile leaves out (DVR rule names; memory only, never served)

    def set_profile(self, profile):
        """channelProfile changed (main): mark the list stale; main then refresh()es it in the background."""
        profile = profile if type(profile) is int else "all"
        if profile != self.profile:
            self.profile = profile
            self.fetched = 0.0  # stale now: the old list is served until main's refresh() lands (no empty page)

    def _load(self):
        row = self.conn.execute("SELECT value, fetched FROM cache WHERE key=?", (cache_key(self.profile),)).fetchone()
        d = json.loads(row[0]) if row else None
        if d is not None and d.get("ord") != ORD:
            return None, 0.0  # 1.3.2.3-dev3: a list saved before the Teamarr-block group order is never served (fetch at once)
        return (d, row[1]) if d is not None else (None, 0.0)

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
            e = c.get("effective_epg_data_id", c.get("epg_data_id"))
            if e is not None:
                row["epg"] = e  # dev91: EPG data id -> its EPG source's time offset (guide.py); absent = none
            if c.get("is_adult"):
                row["adult"] = True  # Dispatcharr's adult flag: never in a kid profile (dev65); absent = not adult
            catchup(row, c)
            out.append(row)
        out.sort(key=lambda c: (c["number"] is None, c["number"] or 0, c["name"]))
        used = {c["group_id"] for c in out}
        ta = {c["group_id"] for c in out if str(c.get("tvg_id") or "").startswith("teamarr-event-")}  # 1.3.2.3: Teamarr groups flagged ta, own block after the rest
        grp = sorted(
            ({"id": g["id"], "name": g["name"], **({"ta": True} if g["id"] in ta else {})} for g in groups if g["id"] in used),
            key=lambda g: (not g.get("ta"), unaccent(g["name"])),  # dev4: Teamarr block first, normal groups after; accents ignored: "Émissions" with E
        )
        return {"channels": out, "groups": grp, "ord": ORD}

    async def _filter(self, data, profile):
        """1.1: keep only the channels of Dispatcharr channel profile `profile` (groups only if still used). The
        profile gone, empty or the call failing -> the full list (logged), never an empty Live page."""
        if profile == "all":
            return data
        try:
            rows = await self.dc.get_json(PROFILES)
            p = next((r for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict) and r.get("id") == profile), None)
            ids = profile_ids(p) if p is not None else None
        except Exception as e:
            log.warning("channel profile %s: profiles call failed (%s), showing all channels", profile, type(e).__name__)
            return data
        if p is None:
            log.warning("channel profile %s not in Dispatcharr, showing all channels", profile)
            return data
        chans = [c for c in data["channels"] if c["id"] in (ids or ())]
        if not chans:
            log.warning("channel profile %s has no channels, showing all channels", profile)
            return data
        used = {c["group_id"] for c in chans}
        return {"channels": chans, "groups": [g for g in data["groups"] if g["id"] in used], "ord": ORD}

    def _has(self, t) -> bool:
        return bool(self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone())

    def _remap_groups(self, groups) -> int:
        """hidden_groups + kid live groups of group ids no longer listed -> the group with the same name. Then
        GKEYS keeps the names of the listed and the still used ids (written only when it changed)."""
        c = self.conn
        if self.gkeys is None:
            row = c.execute("SELECT value FROM meta WHERE key = ?", (GKEYS,)).fetchone()
            try:
                self.gkeys = {int(k): v for k, v in json.loads(row[0]).items()} if row else None
            except (ValueError, TypeError, AttributeError):
                self.gkeys = None
            if self.gkeys is None:  # first dev77 run: the names of the last cached list (before this refresh)
                try:
                    prev = self.data or self._load()[0] or {}
                    self.gkeys = {g["id"]: g["name"] for g in prev.get("groups") or ()}
                except Exception:
                    self.gkeys = {}
        cur = {g["id"]: g["name"] for g in groups}
        used = {r[0] for r in c.execute("SELECT DISTINCT group_id FROM hidden_groups")} if self._has("hidden_groups") else set()
        kcfg = dict(self.kids.cfg) if self.kids is not None else {}
        for cf in kcfg.values():
            used |= set(cf.get("groups") or ())
        gone = {g: self.gkeys[g] for g in used - set(cur) if g in self.gkeys}
        m = remap_groups(gone, groups) if gone else {}
        if m:
            if self._has("hidden_groups"):
                for old, new in m.items():  # OR IGNORE: already hidden under the new id -> the old row just goes
                    c.execute("UPDATE OR IGNORE hidden_groups SET group_id = ? WHERE group_id = ?", (new, old))
                    c.execute("DELETE FROM hidden_groups WHERE group_id = ?", (old,))
            for pid, cf in kcfg.items():
                gs = cf.get("groups") or []
                if any(g in m for g in gs):
                    self.kids.set_cfg(pid, {**cf, "groups": sorted({m.get(g, g) for g in gs})})
            used = {m.get(g, g) for g in used}
            log.info("groups made again under new ids: %s (hidden marks / kid groups moved)", m)
            self.moved["groups"] += len(m)
        keys = {g: self.gkeys[g] for g in used if g in self.gkeys and g not in cur}
        keys.update(cur)
        if keys != self.gkeys:
            self.gkeys = keys
            c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                      (GKEYS, json.dumps({str(k): v for k, v in keys.items()}, ensure_ascii=False)))
        return len(m)

    def _remap_colls(self, chans) -> int:
        """chan_coll_items uuids no longer listed -> the uuid of the one channel with their tvg_id (chan_keys)."""
        c = self.conn
        if not self._has("chan_coll_items"):
            return 0
        now = {ch.get("uuid") for ch in chans}
        gone = {r[0] for r in c.execute("SELECT DISTINCT uuid FROM chan_coll_items")} - now
        if not gone:
            return 0
        keys = {r[0]: r[1] for r in c.execute("SELECT uuid, tvg_id FROM chan_keys WHERE uuid IS NOT NULL")
                if r[0] in gone}
        m = remap_uuids(gone, keys, chans)
        for old, new in m.items():  # OR IGNORE: already in that collection -> the old row just goes
            c.execute("UPDATE OR IGNORE chan_coll_items SET uuid = ? WHERE uuid = ?", (new, old))
            c.execute("DELETE FROM chan_coll_items WHERE uuid = ?", (old,))
        if m:
            log.info("%d channel(s) in collections made again: moved to the new channel by tvg_id", len(m))
            self.moved["uuids"] += len(m)
        return len(m)

    def _remap(self, chans, groups=None):
        """Move favourites (and hidden channels) of ids gone from Dispatcharr to their new id, then keep the keys.
        dev77: hidden / kid groups by name, collection uuids by tvg_id."""
        c = self.conn
        hit = 0
        try:
            if groups is not None:
                hit += self._remap_groups(groups)
            hit += self._remap_colls(chans)
        except Exception:
            log.warning("group / collection remap failed", exc_info=True)
        ids = {ch["id"] for ch in chans} | self.all_ids  # 1.1: filtered out by the channel profile != gone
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
                self.moved["channels"] += 1
                hit += 1
        if hit and self.on_remap:
            self.on_remap()
        c.executemany("INSERT OR REPLACE INTO chan_keys (id, uuid, tvg_id) VALUES (?, ?, ?)",
                      [(ch["id"], ch.get("uuid"), ch.get("tvg_id")) for ch in chans])
        c.commit()

    def _set(self, data, fetched):
        self.data, self.fetched = data, fetched
        self.by_id = {c["id"]: c for c in data["channels"]}
        self.catchup = catchup_count(data["channels"])
        if self.on_logos is not None:
            try:
                self.on_logos(c.get("logo_id") for c in data["channels"])
            except Exception as e:  # warming is a bonus, never breaks the channel list
                log.debug("logo warm hook: %s", type(e).__name__)

    async def _refresh(self):
        try:
            prof = self.profile
            data = await self._fetch()
            self.all_ids = {c["id"] for c in data["channels"]}
            try:
                self._remap(data["channels"], data["groups"])  # the full list: ids / groups only filtered never move
            except Exception:
                log.warning("channel id remap failed", exc_info=True)
            full = data
            data = await self._filter(full, prof)
            if prof != self.profile:  # changed while the profiles call ran: filter again for the new one
                prof = self.profile
                data = await self._filter(full, prof)
            now = time.time()
            raw = await asyncio.to_thread(json.dumps, data)  # dev108: MB-sized blob, dump + write off the loop
            await dbm.write_off(self.conn, "INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                                (cache_key(prof), raw, now))
            ids = {c["id"] for c in data["channels"]}
            self.outside = {c["id"]: c for c in full["channels"] if c["id"] not in ids} if data is not full else {}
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
            if self.data is None:
                await self._refresh()
            elif time.time() - self.fetched > TTL and (self.task is None or self.task.done()):
                # dev143: a stale cached copy after a restart is served at once too (a TV that reconnects right
                # after a deploy waited ~1.5 s for the fetch before its live start)
                self.task = asyncio.create_task(self._background())
            return self.data

    async def find(self, cid: int):
        if cid not in self.by_id:  # hot path (every segment) stays a dict lookup
            try:
                await self.get()
                t = self.task
                if cid not in self.by_id and t is not None and not t.done():
                    await asyncio.shield(t)  # dev143: a new channel may be in the list being fetched
            except Exception as e:
                log.debug("channel refresh on miss %s: %s", cid, type(e).__name__)
        return self.by_id.get(cid)
