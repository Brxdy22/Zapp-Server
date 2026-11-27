"""Dispatcharr sync: two-way favourites through Dispatcharr App Data, shared
with AerioTV (AerioTV docs/DispatcharrSyncSchema.md, schema v3). Favourites two-way;
watch progress (categories.progress) read-only: every pull hands its rows to
on_progress (playback.Playback.set_aerio), Zapp never writes progress back.

One JSON value per user at users/me/app-data/<user>.aeriotv/. PUT replaces the
whole value, so every write GETs it fresh, swaps only categories.favorites and
the envelope, and sends every other byte back as it came. Favourite ids are
Dispatcharr channel ids, the same ids Zapp uses.

Merge is three-way against the last agreed list (meta "aerio.base"): a side
that removed an id since then wins the removal, a side that added one wins the
add, so a TV and Zapp changing favourites at the same time keep both changes.
Ids Zapp does not know (gone, not built yet) are kept, never dropped.

Everything runs in background tasks with short timeouts; the star toggle only
touches SQLite and marks the list dirty.

Reminders (dev65, spec 4.4, categories.reminders): two-way for the default profile. Row = [channelId, start,
end (Unix s), title (<= 60 B), channelName (<= 40 B)], identity channelId + start, future only (rows whose end
passed are dropped), cap 200; removal = absence. Same three-way merge by identity against the last agreed keys
(meta "aerio.remBase"). Zapp's own list lives in meta "rem.rows" (the browsers / TVs of the default profile
read and change it through /api/reminders); rows of channels Zapp does not know are kept. A malformed reminders
sub-object is left alone (never read, never written). Only categories that changed are rewritten.

Profiles (0.5): sync is tied to the default profile (PROFILE = 1) only. Its favourites are the two-way list and
the pulled progress counts for it alone (playback._merged); other profiles never sync. The protocol is unchanged."""
import asyncio
import copy
import hashlib
import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone

import httpx

from . import __version__
from .profiles import DEFAULT as PROFILE

log = logging.getLogger("zapp.sync")

KNOWN_VERSION = 3
CAP = 1000
PROG_CAP = 1000  # spec cap is 300; a little slack, never unbounded
DEBOUNCE = 5.0
BACKOFF = (30, 120, 600)
TIMEOUT = httpx.Timeout(10, connect=5)
LEGACY_KEY = "app.molinete.aerio"
BASE = "/api/accounts/users/me/app-data/"


def user_key(username: str) -> str | None:
    """Spec 2.1: lowercase ASCII, keep [a-z0-9_.-], other bytes -> -hh,
    prefix u if it does not start alnum, cut to 46, append .aeriotv."""
    out = []
    for b in (username or "").encode("utf-8"):
        c = chr(b)
        if "A" <= c <= "Z":
            out.append(c.lower())
        elif ("a" <= c <= "z") or ("0" <= c <= "9") or c in "_.-":
            out.append(c)
        else:
            out.append(f"-{b:02x}")
    s = "".join(out)
    if not s:
        return None
    if not s[0].isalnum():
        s = "u" + s
    return s[:46] + ".aeriotv"


def _ids(raw) -> list[int]:
    """Clean an ids list: ints only (bool is not an id), no duplicates, order kept."""
    out, seen = [], set()
    for x in raw if isinstance(raw, list) else []:
        if isinstance(x, int) and not isinstance(x, bool) and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def merge(base: list[int] | None, local: list[int], remote: list[int]) -> list[int]:
    """Three-way merge. Remote order first, then local adds in local order.
    No base (first sync): union, nothing is removed."""
    b = set(base or ())
    ls, rs = set(local), set(remote)
    out = [i for i in remote if not (i in b and i not in ls)]  # drop local removals
    out += [i for i in local if i not in rs and i not in b]  # local adds
    return out[:CAP]


def _parse(ts):
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def now_iso(after=None) -> str:
    """Now, but always later than every timestamp in `after` (the fetched value):
    devices apply a pull only when updatedAt is newer, so clock skew must not hide a write."""
    t = time.time()
    if isinstance(after, dict):
        stamps = [after.get("updatedAt")] + [c.get("updatedAt") for c in (after.get("categories") or {}).values()
                                             if isinstance(c, dict)]
        t = max([t] + [_parse(x) + 1 for x in stamps])
    return datetime.fromtimestamp(int(t), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


REM_CAP = 200
TITLE_B, NAME_B = 60, 40


def _cut(s, n):
    """s cut to n UTF-8 bytes on a character boundary."""
    s = s if isinstance(s, str) else ""
    b = s.encode("utf-8")
    return s if len(b) <= n else b[:n].decode("utf-8", "ignore")


def rem_row(r, now=None):
    """A clean reminder row [ch, start, end, title, name] or None (bad, or over when now is given)."""
    if not (isinstance(r, list) and len(r) >= 3 and _int(r[0]) and _int(r[1]) and _int(r[2])):
        return None
    ch, s, e = r[0], r[1], r[2]
    if not (0 < ch < 2 ** 53 and 0 < s < e < 2 ** 40) or (now is not None and e <= now):
        return None
    t = r[3] if len(r) > 3 and isinstance(r[3], str) else ""
    n = r[4] if len(r) > 4 and isinstance(r[4], str) else ""
    return [ch, s, e, _cut(t, TITLE_B), _cut(n, NAME_B)]


def rem_key(r) -> str:
    return f"{r[0]}:{r[1]}"


def rems_clean(rows, now=None) -> list:
    """Clean rows, one per identity (first wins), by start, cap REM_CAP."""
    out, seen = [], set()
    for r in rows if isinstance(rows, list) else []:
        c = rem_row(r, now)
        if c is not None and rem_key(c) not in seen:
            seen.add(rem_key(c))
            out.append(c)
    out.sort(key=lambda r: (r[1], r[0]))
    return out[:REM_CAP]


def rems_of(value):
    """(rows, readable) from categories.reminders; None when the sub-object is there but malformed (spec reader
    rule 1: ignore it alone). No value / no category = ([], False)."""
    sub = ((value or {}).get("categories") or {}).get("reminders") if isinstance(value, dict) else None
    if sub is None:
        return [], False
    if not isinstance(sub, dict) or not isinstance(sub.get("data"), dict) or not isinstance(sub["data"].get("rows"), list):
        return None
    return rems_clean(sub["data"]["rows"]), True


def merge_rems(base, local, remote, now) -> list:
    """Three-way merge by identity (base = agreed keys or None: union). Remote rows first (local fields win for a
    shared key: Zapp's title / name), past rows dropped, by start, cap REM_CAP."""
    b = set(base or ())
    lk = {rem_key(r): r for r in local}
    rk = {rem_key(r) for r in remote}
    out = [lk.get(rem_key(r), r) for r in remote if not (rem_key(r) in b and rem_key(r) not in lk)]
    out += [r for k, r in lk.items() if k not in rk and k not in b]
    return rems_clean(out, now)


def favs_of(value: dict) -> list[int]:
    sub = (value.get("categories") or {}).get("favorites")
    if not isinstance(sub, dict) or not isinstance(sub.get("data"), dict):
        return []
    return _ids(sub["data"].get("ids"))


WIPE_MIN = 3  # agreed favourites at or above which an explicitly empty remote list is not taken as "remove all"


def remote_view(value, base):
    """How to read the remote favourites against the last agreed list (base).
    (ids, base for the merge, guard). A missing value, or one without a readable favourites list, is "lost"
    (Lume pitfall: a lost mirror read as deletions wiped favourites): merged as a first sync (union, nothing
    removed), so the local list is kept and written back. An explicitly empty list while WIPE_MIN+ favourites
    were agreed is held (guard True): nothing applied or written; a real clear-all on one side shows up as soon
    as it is not empty or Zapp's own list changes."""
    sub = ((value or {}).get("categories") or {}).get("favorites") if isinstance(value, dict) else None
    readable = isinstance(sub, dict) and isinstance(sub.get("data"), dict) and isinstance(sub["data"].get("ids"), list)
    ids = favs_of(value) if readable else []
    if base and not readable:
        return ids, None, False
    if not ids and len(base or ()) >= WIPE_MIN:
        return ids, base, True
    return ids, base, False


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) < 1e12


def progress_of(value):
    """(stamp, rows) from categories.progress (spec 4.3), or None when the
    sub-object is malformed (spec reader rule 1: ignore it alone, keep local).
    No key / no category = empty. Row out: (kind 'movie'|'episode', vod id,
    series id or None, season, episode, pos s, dur s, updated unix s, done 0|1).
    Bad rows are skipped; titles (row 9) are not used."""
    if value is None:
        return "", []
    sub = (value.get("categories") or {}).get("progress")
    if sub is None:
        return "", []
    if not isinstance(sub, dict) or not isinstance(sub.get("updatedAt"), str) or not isinstance(sub.get("data"), dict):
        return None
    rows = sub["data"].get("rows")
    if not isinstance(rows, list):
        return None
    out, seen = [], set()
    for r in rows:
        if len(out) >= PROG_CAP:
            break
        if not isinstance(r, list) or len(r) < 6:
            continue
        vid, t, pos, dur, upd, fin = r[:6]
        if not (_int(vid) and 0 < vid < 2 ** 53 and t in ("m", "e") and _num(pos) and _num(dur) and _num(upd)):
            continue
        kind = "movie" if t == "m" else "episode"
        if (kind, vid) in seen:
            continue
        seen.add((kind, vid))
        sid = r[6] if kind == "episode" and len(r) > 6 and _int(r[6]) and r[6] > 0 else None
        season = r[7] if len(r) > 7 and _int(r[7]) and r[7] >= 0 else 0
        ep = r[8] if len(r) > 8 and _int(r[8]) and r[8] >= 0 else 0
        out.append((kind, vid, sid, season, ep, float(max(0, pos)), float(max(0, dur)), float(upd),
                    1 if fin == 1 or fin is True else 0))
    return sub["updatedAt"], out


def check(value) -> str | None:
    """None if the value may be read and written, else why not (spec 3, reader rules)."""
    if not isinstance(value, dict):
        return "malformed"
    v = value.get("schemaVersion")
    if not isinstance(v, int) or isinstance(v, bool):
        return "malformed"
    if v > KNOWN_VERSION:
        return f"newer schema v{v}"
    if v < KNOWN_VERSION:
        return f"old schema v{v}"  # an AerioTV device migrates it; Zapp does not
    if not isinstance(value.get("categories"), dict):
        return "malformed"
    return None


def build(value: dict | None, ids: list[int] | None, device_id: str, ts: str, rems: list | None = None) -> dict:
    """New value: the fetched one with only favourites (ids not None) / reminders (rems not None) + envelope
    replaced."""
    out = copy.deepcopy(value) if value else {"schemaVersion": KNOWN_VERSION, "categories": {}}
    cats = out.setdefault("categories", {})
    for name, member, v in (("favorites", "ids", ids), ("reminders", "rows", rems)):
        if v is None:
            continue
        old = cats.get(name) if isinstance(cats.get(name), dict) else {}
        sub = dict(old)  # keeps "extra" and any unknown sub-object fields
        data = dict(old.get("data")) if isinstance(old.get("data"), dict) else {}
        data[member] = v  # unknown data members round-trip
        sub.update(updatedAt=ts, deviceId=device_id, data=data)
        cats[name] = sub
    out.update(schemaVersion=KNOWN_VERSION, deviceId=device_id, platform="web",
               appVersion=f"zapp-{__version__}", updatedAt=ts)
    return out


def compact(value: dict) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _why(e) -> str:
    """Short, secret-free reason for the status / log: a SQLite error keeps its message ("database is
    locked"), an HTTP status its code; anything else only its type (an httpx message may carry a URL)."""
    if isinstance(e, httpx.TransportError):
        return "Dispatcharr unreachable"
    if isinstance(e, sqlite3.Error):
        return f"{type(e).__name__}: {str(e)[:120]}"
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}"
    return type(e).__name__


class FavSync:
    def __init__(self, dc, conn, mode: str | None = None, backup_dir=None):
        self.dc = dc
        self.conn = conn
        self.backup_dir = backup_dir
        # DISPATCHARR_SYNC: on (default) | read (pull only, never PUT) | off.
        # AERIO_SYNC is the old name, still read as a deprecated fallback (DISPATCHARR_SYNC wins).
        self.mode = (mode or os.environ.get("DISPATCHARR_SYNC") or os.environ.get("AERIO_SYNC") or "on").lower()
        self.lock = asyncio.Lock()
        self.key = None
        self.dirty = False
        self.rev = 0  # bumps when sync changes the local list (frontend refetches)
        self.state = "off" if self.mode == "off" else "idle"
        self.error = ""
        self.last_ok = 0.0
        self.last_pull = 0.0
        self.fails = 0
        self._timer = None
        self._due = 0.0
        self._retry = None
        self.on_progress = None  # async (rows) -> None; set by main (Playback.set_aerio in a thread)
        self.prog_rev = 0  # bumps when pulled progress changed (frontend refetches played marks)
        self.seen = None  # hash of the value as last read (peek / dwatch.py)
        self.rem_rev = 0  # bumps when the reminders changed (browsers / TVs refetch /api/reminders)
        self.rem_slack = 0  # dev91: seconds a reminder is kept past its source-time end (largest EPG offset ahead)
        self.device_id = self._meta("aerio.deviceId")
        if not self.device_id:
            self.device_id = str(uuid.uuid4()).upper()
            self._set_meta("aerio.deviceId", self.device_id)

    # --- SQLite helpers (fast, sync; called on the event loop) ---
    def _meta(self, k):
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (k,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, k, v):
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (k, v))
        self.conn.commit()

    def base(self):
        raw = self._meta("aerio.base")
        try:
            return _ids(json.loads(raw)) if raw is not None else None
        except ValueError:
            return None

    def _set_base(self, ids):
        self._set_meta("aerio.base", json.dumps(ids))

    def local(self) -> list[int]:
        """The default profile's favourites: the only list Dispatcharr sync reads or writes (PROFILE)."""
        return [r[0] for r in self.conn.execute(
            "SELECT channel_id FROM favourites WHERE profile_id = ? ORDER BY pos, channel_id", (PROFILE,))]

    def _set_local(self, ids):
        if ids == self.local():
            return
        self.conn.execute("DELETE FROM favourites WHERE profile_id = ?", (PROFILE,))
        self.conn.executemany("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (?, ?, ?)",
                              [(PROFILE, c, i) for i, c in enumerate(ids)])
        self.conn.commit()
        self.rev += 1

    # --- reminders (default profile; meta, tiny) ---
    def rems(self) -> list:
        raw = self._meta("rem.rows")
        try:
            return rems_clean(json.loads(raw), time.time() - self.rem_slack) if raw else []
        except ValueError:
            return []

    def set_rems(self, rows):
        """Store the list; any change bumps rem_rev (status "rem": the profile's other devices refetch)."""
        rows = rems_clean(rows, time.time() - self.rem_slack)
        if rows == self.rems():
            return rows
        self._set_meta("rem.rows", json.dumps(rows, separators=(",", ":"), ensure_ascii=False))
        self.rem_rev += 1
        return rows

    def edit_rems(self, add=(), dele=()):
        """/api/reminders: add rows, drop keys (the route then calls changed(): push like a star toggle)."""
        gone = set(dele)
        cur = [r for r in self.rems() if rem_key(r) not in gone]
        have = {rem_key(r) for r in cur}
        return self.set_rems(cur + [r for r in add if rem_key(r) not in have])

    def rem_base(self):
        raw = self._meta("aerio.remBase")
        try:
            v = json.loads(raw) if raw is not None else None
        except ValueError:
            return None
        return [k for k in v if isinstance(k, str)] if isinstance(v, list) else None

    def _backup(self, value):
        """Once, before Zapp's first ever write: keep the untouched value (private file)."""
        if self.backup_dir is None:
            return
        d = Path(self.backup_dir)
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"aerio-appdata-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(compact(value))
        self._set_meta("aerio.backup", f.name)
        log.info("[DSYNC] backup saved before first write: %s", f.name)

    def status(self) -> dict:
        return {"state": self.state, "error": self.error, "lastOk": self.last_ok, "rev": self.rev,
                "pending": self.dirty, "mode": self.mode, "prog": self.prog_rev, "rem": self.rem_rev}

    # --- remote ---
    async def _key(self):
        if self.key is None:
            me = await self.dc.get_json("/api/accounts/users/me/", timeout=TIMEOUT)
            self.key = user_key(me.get("username", ""))
            if self.key is None:
                raise RuntimeError("no username")
        return self.key

    @staticmethod
    def _sig(r) -> str:
        return "404" if r.status_code == 404 else hashlib.sha1(r.content).hexdigest()

    async def peek(self) -> str | None:
        """Hash of the App Data value as Dispatcharr has it now (one small GET, nothing merged), for the change
        watch (dwatch.py): it differs from `seen` when someone else changed it. None when sync is off."""
        if self.mode == "off":
            return None
        r = await self.dc.get(f"{BASE}{await self._key()}/", timeout=TIMEOUT)
        if r.status_code != 404:
            r.raise_for_status()
        return self._sig(r)

    async def _fetch(self):
        """(value or None if absent, read_only reason or None)."""
        key = await self._key()
        r = await self.dc.get(f"{BASE}{key}/", timeout=TIMEOUT)
        self.seen = self._sig(r)  # what the change watch compares with (peek)
        if r.status_code == 404:
            # Not moved to <user>.aeriotv yet: read the legacy key, but never write
            # (an AerioTV device does the one-time move, spec 6.5)
            lr = await self.dc.get(f"{BASE}{LEGACY_KEY}/", timeout=TIMEOUT)
            if lr.status_code == 200:
                return lr.json(), "legacy key (open AerioTV once to move it)"
            if lr.status_code != 404:
                lr.raise_for_status()
            return None, None
        r.raise_for_status()
        return r.json(), None

    async def _sync(self, push: bool):
        """GET, merge, apply locally, PUT if needed and allowed. Caller holds the lock."""
        if self.mode == "off":
            return
        self.state = "syncing"
        value, ro = await self._fetch()
        why = check(value) if value is not None else None
        if why:
            # Spec reader rules 1-2: ignore it, never overwrite it
            log.warning("[DSYNC] skip %s: %s", self.key, why)
            self.state, self.error = "skipped", why
            return
        await self._progress(value)
        remote, base, hold = remote_view(value, self.base())
        was_dirty = self.dirty
        self.dirty = False  # local edits from here on are caught by the next push
        result = None  # None: favourites left alone this round
        if hold and not was_dirty:
            log.warning("[DSYNC] %s: remote favourites empty, %d agreed: kept, nothing applied", self.key, len(base))
        else:
            result = merge(base, self.local(), remote)
            self._set_local(result)
        now = time.time()
        rv = rems_of(value)
        rems = rkeys = None  # None: reminders left alone (malformed remote sub-object)
        if rv is None:
            log.warning("[DSYNC] malformed %s reminders, left alone", self.key)
        else:
            rrows, readable = rv
            cut = now - self.rem_slack  # same keep-until as rems() (no push loop over kept rows)
            rkeys = [rem_key(r) for r in rrows if r[2] > cut]
            rems = self.set_rems(merge_rems(self.rem_base() if readable else None, self.rems(), rrows, cut))
        self.last_pull = now
        fav_same = result is None or result == remote
        rem_same = rems is None or [rem_key(r) for r in rems] == rkeys
        if fav_same and rem_same:
            if result is not None:
                self._set_base(result)
            if rems is not None:
                self._set_meta("aerio.remBase", json.dumps([rem_key(r) for r in rems]))
            if result is None and rem_same:
                self.state, self.error = "ok", ""
                return
        elif self.mode != "on" or ro:
            self.dirty = was_dirty
            self.state, self.error = "readonly", ro or "read-only mode"
            return
        else:
            if value is not None and not self._meta("aerio.backup"):
                self._backup(value)
            body = compact(build(value, None if fav_same else result, self.device_id, now_iso(value),
                                 None if rem_same else rems))
            r = await self.dc.put(f"{BASE}{self.key}/", content=body.encode(),
                                  headers={"Content-Type": "application/json"}, timeout=TIMEOUT)
            if r.status_code >= 300:
                self.dirty = True
                if r.status_code < 500:
                    log.warning("[DSYNC] PUT %s %d %s", self.key, r.status_code, r.text[:200])
                    self.state, self.error = "error", f"write refused ({r.status_code})"
                    return
                r.raise_for_status()
            log.info("[DSYNC] PUT %s %d bytes, %d favourites, %d reminders", self.key, len(body),
                     len(result or ()), len(rems or ()))
            if result is not None:
                self._set_base(result)
            if rems is not None:
                self._set_meta("aerio.remBase", json.dumps([rem_key(r) for r in rems]))
        self.state, self.error, self.last_ok, self.fails = "ok", "", time.time(), 0

    async def _progress(self, value):
        """Read-only progress pull: hand the rows on when they changed since the last pull."""
        if self.on_progress is None:
            return
        p = progress_of(value)
        if p is None:
            log.warning("[DSYNC] malformed %s progress, ignored", self.key)
            return
        stamp, rows = p
        if not stamp and not rows and self._meta("aerio.progSig"):
            # no value / no progress category after a good pull: a lost mirror, not "nothing watched": keep the rows
            log.warning("[DSYNC] %s progress missing, kept the last rows", self.key)
            return
        sig = stamp + ":" + hashlib.sha1(json.dumps(rows).encode()).hexdigest()[:16]
        if sig == self._meta("aerio.progSig"):
            return
        try:
            await self.on_progress(rows)
        except Exception as e:  # never fails the favourites sync
            log.warning("[DSYNC] progress apply failed: %s", type(e).__name__)
            return
        self._set_meta("aerio.progSig", sig)
        self.prog_rev += 1
        log.info("[DSYNC] progress in rows=%d", len(rows))

    async def run(self, push: bool = False):
        """One sync, errors become status (never raised)."""
        async with self.lock:
            try:
                await self._sync(push)
            except Exception as e:
                self.fails += 1
                self.state = "error"
                self.error = _why(e)
                log.warning("[DSYNC] sync failed: %s", self.error)
                if self.dirty or push:
                    self.dirty = True
                    self._schedule_retry()
        return self.status()

    async def pull(self):
        """Browser-driven pull; a second tab within 20 s gets the fresh status."""
        if time.time() - self.last_pull < 20 and self.state == "ok":
            return self.status()
        return await self.run()

    def _schedule_retry(self):
        if self._retry and not self._retry.done():
            return
        delay = BACKOFF[min(self.fails, len(BACKOFF)) - 1]

        async def later():
            await asyncio.sleep(delay)
            if self.dirty:
                await self.run(push=True)

        self._retry = asyncio.create_task(later())

    def changed(self):
        """Local toggle: push 5 s after the last change (debounced). The timer
        is never cancelled mid-PUT: it just waits until the deadline settles."""
        if self.mode == "off":
            return
        self.dirty = True
        self._due = time.monotonic() + DEBOUNCE
        if self._timer and not self._timer.done():
            return

        async def later():
            while True:
                while (left := self._due - time.monotonic()) > 0:
                    await asyncio.sleep(left)
                await self.run(push=True)
                # a toggle during that PUT found this task still running: go again
                if not (self.dirty and self.state == "ok"):
                    break

        self._timer = asyncio.create_task(later())

    async def close(self):
        """Flush a pending write on shutdown (short, best effort)."""
        for t in (self._timer, self._retry):
            if t and not t.done():
                t.cancel()
        if self.dirty and self.mode == "on":
            try:
                await asyncio.wait_for(self.run(push=True), 8)
            except Exception as e:
                log.debug("final sync push failed: %s", type(e).__name__)
