"""DVR recordings (stage S1, read-only): a thin proxy over Dispatcharr's GET /api/channels/recordings/.

Each row is normalized to {id, ch, title, sub, start, end, status, poster, progress, size, series, kid_ok}.
Nothing from Dispatcharr's server-owned keys (file_path, _hls_dir, file_name, file_url, output_file_url) or
any URL ever leaves this module: posters go through Zapp's own logo proxy (/api/logo/<id>).

One list cached TTL s for every caller (Recordings page, guide markers, Server tab later); invalidate() drops it
(later stages call it after every Zapp write). Kids: only rows an adult marked custom_properties.zapp.kid_ok.

S3 (dev97) writes: create (EPG-based when a programme is given, else a manual range), stop, extend, delete,
the Zapp tag custom_properties.zapp (read-modify-write: other keys kept) and the guard's start move. Every write
drops the cached list. Dispatcharr errors come back as DvrError with a short clean message (never its body text
verbatim: it may carry paths).

Disk free: the recordings folder when Zapp can see it (DVR_DIR), else Zapp's data dir (same volume on this host;
the recordings folder is not mounted into Zapp on purpose: API only).
S8 (dev104) disk guard: free space read at most once per DISK_TTL s (one shutil.disk_usage call, cached for every
caller); new recordings / series rules / extends are refused below the dvrMinFreeGb setting unless the user confirms
(confirm_disk); running recordings are never stopped and nothing is ever deleted automatically."""
import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

log = logging.getLogger("zapp.dvr")

PATH = "/api/channels/recordings/"
TTL = 10.0
STATUSES = ("scheduled", "recording", "completed", "stopped", "interrupted", "failed")
GB = 1024 ** 3
ACTIVE = ("scheduled", "recording")
MARK_BYTES = 2560  # dev105: X-Zapp-Dvr header cap (nearest starts kept); with RULE_BYTES ~4 KB of headers at most
RULE_BYTES = 1536  # dev105: X-Zapp-Dvr-Rules cap; more rules = X-Zapp-Dvr-Rules-More (the UI reads /api/dvr/rules)
FINISHED = ("completed", "stopped", "interrupted")  # with a file: playable (dev99)
SERVER_KEYS = ("file_path", "_hls_dir", "file_name", "file_url", "output_file_url")  # Dispatcharr-owned, never sent
PROG_KEYS = {"id": 0, "title": 300, "sub_title": 300, "description": 2000, "start_time": 40, "end_time": 40,
             "tvg_id": 200}
TIMEOUT = 10
CORE = "/api/core/settings/"  # dev106: Dispatcharr core settings (key dvr_settings: pre / post offset minutes)
OFFS_TTL = 60.0  # s the offsets read is reused
DISK_TTL = 30.0  # dev104: s one free space read is reused (Server tab, Recordings header, every write check)


class DvrError(Exception):
    def __init__(self, status: int, msg: str, reason: str = ""):
        super().__init__(msg)
        self.status = status
        self.msg = msg
        self.reason = reason  # dev106: short machine word for the UI (kid PATCH refusals), "" = none


def iso(t: int) -> str:
    """epoch s -> ISO UTC (what Dispatcharr's DRF DateTimeField reads). dev105: a time out of range is a 400."""
    try:
        return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, ValueError, OSError):
        raise DvrError(400, "bad time")


TS_MAX = 4102444800  # 2100-01-01 UTC: a time past this (or before 1970) is junk, never a recording


def epg_iso(t: int) -> str:
    """epoch s -> the ISO form Dispatcharr's series rules write into custom_properties.program
    (ProgramData.start_time.isoformat(): "2026-11-28T20:00:00+00:00")."""
    return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).isoformat()


def clean_program(p) -> dict | None:
    """The guide's programme for an EPG-based recording: known keys only, strings capped, None when unusable.
    dev103: start_time / end_time rewritten to Dispatcharr's own isoformat. Its series rule evaluation dedupes an
    airing against existing rows by the exact (program.tvg_id, start_time, end_time) strings; the browser's
    toISOString ("...:00.000Z") never matched, so a show recorded by hand was recorded a 2nd time by a rule."""
    if not isinstance(p, dict):
        return None
    out = {}
    for k, n in PROG_KEYS.items():
        v = p.get(k)
        if k == "id":
            if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                out[k] = v
        elif isinstance(v, str) and v.strip():
            out[k] = v.strip()[:n]
    for k in ("start_time", "end_time"):
        if k in out:
            t = _ts(out[k])
            if t is None:
                del out[k]
            else:
                out[k] = epg_iso(t)
    return out if out.get("title") else None


def _detail(r) -> str:
    """A short refusal reason from a Dispatcharr error body, only the known safe ones."""
    try:
        d = r.json()
    except Exception:
        return ""
    txt = json_text(d).lower()
    if "end time must be in the future" in txt:
        return "programme already ended"
    if "extra_minutes" in txt:
        return "bad extra minutes"
    if "already" in txt or "terminal" in txt or "not recording" in txt:
        return "recording already finished"
    return ""


def json_text(d) -> str:
    if isinstance(d, str):
        return d
    if isinstance(d, dict):
        return " ".join(json_text(v) for v in d.values())
    if isinstance(d, list):
        return " ".join(json_text(v) for v in d)
    return ""


def check(r, what: str):
    """Raise DvrError for a non-2xx Dispatcharr answer: 404 / 409 pass through, other 4xx = 400, 5xx = 502."""
    c = r.status_code
    if 200 <= c < 300:
        return
    if c == 404:
        raise DvrError(404, "recording not found")
    if c == 409:
        raise DvrError(409, _detail(r) or "recording already finished")
    if 400 <= c < 500:
        raise DvrError(400, _detail(r) or f"Dispatcharr refused the {what}")
    raise DvrError(502, "dispatcharr unavailable")


def _ts(v):
    """ISO time (Dispatcharr) -> epoch seconds int, or None."""
    if not isinstance(v, str) or not v:
        return None
    try:
        t = dt.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        s = int(t.timestamp())
    except (ValueError, OverflowError, OSError):  # year 1 / 9999 with an offset: out of range, not a 500
        return None
    return s if 0 < s < TS_MAX else None


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _str(v, n=300):
    return v.strip()[:n] if isinstance(v, str) else ""


def from_rule(prog) -> bool:
    """A series rule's row: Dispatcharr's evaluation snapshot of the programme (original_air_date / season keys).
    Zapp's own programme snapshot (PROG_KEYS) never has them."""
    return isinstance(prog, dict) and ("original_air_date" in prog or "season" in prog)


def is_hand(cp) -> bool:
    """dev105: a row made by hand in Zapp (a rule delete always keeps it). New rows carry zapp.hand = true from
    create(). Older rows have no flag: hand-made when they have a zapp tag AND are not a rule's row (a kid mark or a
    guard tag on a rule's row adds a zapp dict too, so the dict alone is no proof). Safe side: a flagged row, or a
    Zapp-tagged row without the rule snapshot, is never treated as the rule's."""
    z = cp.get("zapp") if isinstance(cp, dict) else None
    if not isinstance(z, dict):
        return False
    if z.get("hand") is True:
        return True
    if "hand" in z:
        return False
    return not from_rule(cp.get("program"))


def _series(cp, prog):
    """Episode label ("S2E5", the on-screen one, or the recurring rule name), or None."""
    s, e = _int(prog.get("season")), _int(prog.get("episode"))
    if s is not None and e is not None:
        return f"S{s}E{e}"
    ons = _str(prog.get("onscreen_episode"), 40)
    if ons:
        return ons
    rule = cp.get("rule")
    if isinstance(rule, dict) and rule.get("type") == "recurring":
        return _str(rule.get("name"), 80) or "recurring"
    return None


def normalize(row: dict, now: float | None = None) -> dict | None:
    """One Dispatcharr Recording -> the Zapp row (None for junk)."""
    if not isinstance(row, dict) or _int(row.get("id")) is None:
        return None
    now = time.time() if now is None else now
    cp = row.get("custom_properties")
    cp = cp if isinstance(cp, dict) else {}
    prog = cp.get("program")
    prog = prog if isinstance(prog, dict) else {}
    start, end = _ts(row.get("start_time")), _ts(row.get("end_time"))
    st = cp.get("status")
    if not isinstance(st, str) or not st:
        # Rows are created without a status (Zapp's own creates, series rules): Dispatcharr treats them as scheduled
        # until run_recording writes "recording". A row whose window is on now (a "record now", start clamped to now)
        # is starting this second: dev98 calls it recording (dev97 said "unknown", so the first Record click showed
        # no marker for the 10 s list cache and the user clicked again = a duplicate recording).
        if start is not None and start > now:
            st = "scheduled"
        elif start is not None and end is not None and start <= now < end:
            st = "recording"
        else:
            st = "unknown"
    st = st.strip()[:32].lower()
    if st == "completed":
        progress = 1.0
    elif st == "recording" and start is not None and end is not None and end > start:
        progress = round(min(1.0, max(0.0, (now - start) / (end - start))), 3)
    else:
        progress = 0.0
    size = _int(cp.get("file_size"))
    if size is None:
        size = _int(cp.get("bytes_written"))
    lid = _int(cp.get("poster_logo_id"))
    z = cp.get("zapp")
    own = isinstance(z, dict)  # dev103: made (or tagged) by Zapp; a series rule's rows carry no zapp key
    if own and z.get("skipped") == "duplicate":
        return None  # dev103: a rule's copy of a show already recorded by hand (guard: stopped, never records)
    # dev99: something to play (a flag only: paths stay here). In progress: the HLS dir; finished: an MKV that is
    # not empty (a stop before the first segment leaves 0 bytes and no remux).
    if st == "recording":
        play = True
    elif st in FINISHED:
        play = bool(cp.get("remux_success") is True or (size or 0) > 0 or (_int(cp.get("bytes_written")) or 0) > 0)
    else:
        play = False
    ch = row.get("channel")
    if isinstance(ch, dict):  # nested serializer on some builds
        ch = ch.get("id")
    return {
        "id": row["id"],
        "ch": _int(ch),
        "title": _str(prog.get("title")) or _str(cp.get("description")) or "Recording",
        "sub": _str(prog.get("sub_title")),
        "start": start,
        "end": end,
        "status": st,
        "poster": f"/api/logo/{lid}" if lid is not None else None,
        "progress": progress,
        "size": size,
        "series": _series(cp, prog),
        "kid_ok": own and z.get("kid_ok") is True,
        "play": play,
        # dev103: a series rule's row (Dispatcharr's evaluation snapshot: original_air_date / season keys, no zapp
        # tag). The Recordings page shows a "Series" mark; the guard skips one that doubles a hand recording.
        "rule": not is_hand(cp) and from_rule(prog),  # dev105: a kid-marked rule row is still the rule's
    }


def counts(rows) -> dict:
    c = {"total": len(rows)}
    for s in STATUSES:
        c[s] = 0
    for r in rows:
        c[r["status"]] = c.get(r["status"], 0) + 1
    return c


def disk_path(data_dir: Path) -> tuple[Path, str]:
    """(path to measure, "recordings" | "data")."""
    d = os.environ.get("DVR_DIR") or "/data/recordings"
    p = Path(d)
    if p.is_dir():
        return p, "recordings"
    return Path(data_dir), "data"


class Dvr:
    def __init__(self, dc, data_dir: Path, ttl: float = TTL):
        self.dc = dc
        self.ttl = ttl
        self.disk, self.disk_src = disk_path(data_dir)
        self.lock = asyncio.Lock()
        self.rows = None  # normalized, newest start first
        self.fetched = float("-inf")
        self.gen = 0  # dev105: bumps on every invalidate (a list read across a write is not kept as fresh)
        self.ok = False  # the last list read worked (the UI shows DVR actions only then)
        self.mk = (None, None)  # (rows, (header json, etag tag)) guide markers memo
        self.clock = asyncio.Lock()  # dev98: one create at a time (a double click cannot make two recordings)
        self.ix = (None, {})  # dev99: (rows, {id: row}) lookup memo per list
        # dev103 series rules: raw list memo (TTL like the recordings), its guide header memo, one write at a time
        self.rraw = None
        self.rfetched = float("-inf")
        self.rlock = asyncio.Lock()
        self.rclock = asyncio.Lock()
        self.rtask = None
        self.rmk = (None, None)
        self.settings = None  # dev104: app Settings (dvrMinFreeGb / dvrWarnFreeGb); None = the defaults
        self.dfree = (float("-inf"), None)  # dev104: (monotonic read time, GB free or None)
        self.dlim = None  # dev104: (min GB, warn GB) memo; dropped on a settings save (limits_changed)
        self.offs = (float("-inf"), (0, 0))  # dev106: (monotonic read time, (pre s, post s)) Dispatcharr DVR offsets

    def invalidate(self):
        """Drop the cached list (call after every Zapp write). dev105: also marks a read already in flight as
        stale (gen), so a list fetched before the write never lands as fresh (a removed kid mark kept for TTL s)."""
        self.fetched = float("-inf")
        self.gen += 1

    async def _fetch(self):
        d = await self.dc.get_json(PATH)
        if isinstance(d, dict):  # paginated build
            d = d.get("results") or []
        now = time.time()
        rows = [r for r in (normalize(x, now) for x in (d if isinstance(d, list) else [])) if r is not None]
        rows.sort(key=lambda r: -(r["start"] or 0))
        return rows

    async def list(self) -> list:
        """One cached list for every caller (TTL s); a failed refresh keeps the old list for TTL more."""
        if self.rows is not None and time.monotonic() - self.fetched < self.ttl:
            return self.rows
        async with self.lock:
            if self.rows is not None and time.monotonic() - self.fetched < self.ttl:
                return self.rows
            g = self.gen
            try:
                self.rows = await self._fetch()
                self.ok = True
            except Exception as e:
                self.ok = False
                if self.rows is None:
                    raise
                log.warning("recordings refresh failed: %s", type(e).__name__)
            self.fetched = time.monotonic() if g == self.gen else float("-inf")
            return self.rows

    async def get(self, rid: int):
        """dev99: one normalized row by id from the cached list (playback, kid check), None when not in it."""
        rows = await self.list()
        if self.ix[0] is not rows:
            self.ix = (rows, {r["id"]: r for r in rows})
        return self.ix[1].get(rid)

    def free_gb(self):
        """GB free on the measured disk (None = unreadable), one disk_usage call per DISK_TTL s."""
        t, v = self.dfree
        now = time.monotonic()
        if now - t < DISK_TTL:
            return v
        try:
            v = round(shutil.disk_usage(self.disk).free / GB, 1)
        except OSError:
            v = None
        self.dfree = (now, v)
        return v

    async def free(self):
        """free_gb() without a thread hop while the cached read is fresh."""
        t, v = self.dfree
        if time.monotonic() - t < DISK_TTL:
            return v
        return await asyncio.to_thread(self.free_gb)

    def limits(self) -> tuple[int, int]:
        """(min GB, warn GB) from the settings (memo until limits_changed)."""
        if self.dlim is None:
            from .settings import DEFAULTS, disk_limits

            try:
                s = self.settings.get()["settings"] if self.settings is not None else DEFAULTS
            except Exception:
                s = DEFAULTS
            self.dlim = disk_limits(s)
        return self.dlim

    def limits_changed(self):
        self.dlim = None

    async def disk_facts(self) -> dict:
        """{free_gb, low, min_gb, warn_gb}: low = free below the warn threshold (unknown free = not low)."""
        free = await self.free()
        mn, wn = self.limits()
        return {"free_gb": free, "low": free is not None and free < wn, "min_gb": mn, "warn_gb": wn}

    async def disk_refuse(self, confirm: bool = False):
        """None = go on; else the 409 body {error: disk_low, free_gb, min_gb, message}. Unknown free never refuses;
        confirm (the user said "record anyway") never refuses."""
        if confirm:
            return None
        free = await self.free()
        mn = self.limits()[0]
        if free is None or free >= mn:
            return None
        return {"error": "disk_low", "free_gb": free, "min_gb": mn,
                "message": f"Only {free:g} GB free on the recordings disk (minimum {mn} GB)"}

    async def body(self, kid: bool) -> dict:
        rows = await self.list()
        if kid:
            rows = [r for r in rows if r["kid_ok"]]
            return {"items": rows, "counts": counts(rows)}
        # dev100: the Recordings page header (disk free); kid profiles never see disk facts. dev104: + low / limits
        return {"items": rows, "counts": counts(rows), **await self.disk_facts()}

    async def status(self) -> dict:
        rows = await self.list()
        c = counts(rows)
        return {"count": c["total"], "recording": c["recording"], "scheduled": c["scheduled"],
                **await self.disk_facts(), "disk": self.disk_src}

    # ---------- guide markers (dev97) ----------
    def marks(self, lo=None, hi=None):
        """(json, tag) of [[ch, start, end, id, 1 if recording else 0], ...] for scheduled / recording rows that
        overlap the guide window lo..hi (Unix s, None = open), nearest start first, cut at MARK_BYTES (dev105: the
        list is newest start first, so a long series once pushed the soon ones out). From the cached list only (never
        fetches); memo per list object + window. None: no usable list (DVR unreachable)."""
        rows = self.rows
        if rows is None or not self.ok:
            return None
        key = (rows, lo, hi)
        if self.mk[0] is not None and self.mk[0][0] is rows and self.mk[0][1:] == key[1:]:
            return self.mk[1]
        act = sorted((r for r in rows if r["status"] in ACTIVE and r["ch"] and r["start"] is not None
                      and r["end"] is not None and (lo is None or r["end"] > lo) and (hi is None or r["start"] < hi)),
                     key=lambda r: (r["start"], r["id"]))
        parts, n = [], 2
        for r in act:
            t = json.dumps([r["ch"], r["start"], r["end"], r["id"], 1 if r["status"] == "recording" else 0],
                           separators=(",", ":"))
            if n + len(t) + 1 > MARK_BYTES:
                break
            parts.append(t)
            n += len(t) + 1
        j = "[" + ",".join(parts) + "]"
        tag = hashlib.blake2b(j.encode(), digest_size=6).hexdigest() if parts else ""
        self.mk = (key, (j, tag))
        return self.mk[1]

    # ---------- writes (dev97) ----------
    def _base(self, rid: int) -> str:
        return f"{PATH}{int(rid)}/"

    async def _done(self):
        """After a write: fresh list now (guide markers, the guard), a failed read keeps the old one."""
        self.invalidate()
        try:
            await self.list()
        except Exception as e:
            log.debug("recordings re-read: %s", type(e).__name__)

    async def active_overlap(self, ch: int, start: int, end: int):
        """dev98 idempotency: a scheduled / recording row of channel ch covering [start, end) by at least a minute
        (or the whole window when shorter), or None. From the list (cached TTL s, fresh after every write)."""
        need = min(60, max(1, end - start))
        for r in await self.list():
            if (r["ch"] == ch and r["status"] in ACTIVE and r["start"] is not None and r["end"] is not None
                    and min(r["end"], end) - max(r["start"], start) >= need):
                return r
        return None

    async def create(self, ch: int, start: int, end: int, program: dict | None, kid_ok: bool) -> dict:
        cp = {"zapp": {"kid_ok": bool(kid_ok), "hand": True}}  # dev105: hand = made here (rule delete keeps it)
        if program:
            cp["program"] = program
        body = {"channel": int(ch), "start_time": iso(start), "end_time": iso(end), "custom_properties": cp}
        r = await self.dc.post(PATH, json=body, timeout=TIMEOUT)
        check(r, "recording")
        try:
            row = normalize(r.json())
        except Exception:
            row = None
        await self._done()
        log.info("dvr: recording %s scheduled on channel %s (%s..%s)", row and row["id"], ch, iso(start), iso(end))
        return row

    async def stop(self, rid: int):
        r = await self.dc.post(self._base(rid) + "stop/", timeout=TIMEOUT)
        check(r, "stop")
        await self._done()

    async def extend(self, rid: int, minutes: int):
        r = await self.dc.post(self._base(rid) + "extend/", json={"extra_minutes": int(minutes)}, timeout=TIMEOUT)
        check(r, "extend")
        await self._done()

    async def delete(self, rid: int):
        r = await self.dc.delete(self._base(rid), timeout=TIMEOUT)
        check(r, "delete")
        await self._done()

    async def raw(self, rid: int) -> dict:
        r = await self.dc.get(self._base(rid), timeout=TIMEOUT)
        check(r, "read")
        d = r.json()
        if not isinstance(d, dict):
            raise DvrError(502, "dispatcharr unavailable")
        return d

    async def offsets(self):
        """dev106: Dispatcharr's DVR pre / post offsets in seconds (cached OFFS_TTL s). A custom_properties PATCH
        that carries `program` makes Dispatcharr apply them to the row's start / end again; tag() sends start /
        end shifted back by them so the window stays as it is. A failed read keeps the last known value (start:
        0 / 0, the Dispatcharr default) for OFFS_TTL s: a refused settings read never blocks the write."""
        t, v = self.offs
        if time.monotonic() - t < OFFS_TTL:
            return v
        try:
            d = await self.dc.get_json(CORE, timeout=TIMEOUT)
        except Exception as e:
            log.debug("dvr offsets: %s", type(e).__name__)
            self.offs = (time.monotonic(), v)
            return v
        rows = d.get("results") if isinstance(d, dict) else d
        val = {}
        for r in rows if isinstance(rows, list) else ():
            if isinstance(r, dict) and r.get("key") == "dvr_settings":
                val = r.get("value")
                if isinstance(val, str):
                    try:
                        val = json.loads(val)
                    except ValueError:
                        val = {}
                break
        val = val if isinstance(val, dict) else {}

        def mins(k):
            try:
                return max(0, int(val.get(k) or 0)) * 60
            except (TypeError, ValueError):
                return 0

        v = (mins("pre_offset_minutes"), mins("post_offset_minutes"))
        self.offs = (time.monotonic(), v)
        return v

    async def tag(self, rid: int, extra: dict | None = None, only_scheduled: bool = False, kid: bool = False,
                  **zapp):
        """Merge keys into custom_properties.zapp (and `extra` top-level keys) without touching the others:
        read-modify-write (Dispatcharr replaces the whole dict on PATCH, so it must be sent whole). Server-owned
        keys are left out (Dispatcharr keeps its own). only_scheduled: False (no write) when the recording is no
        longer scheduled.
        dev106: kid = the kid mark (UI): refused 409 while recording (reason "recording": a PATCH there would clamp
        its start to now) and once finished (reason "finished": Dispatcharr refuses a row whose end passed); no
        write when the mark is already so. A row with `program` gets start / end sent shifted back by the DVR
        offsets (Dispatcharr re-applies them on such a PATCH). An offsets read that went to Dispatcharr is followed
        by a fresh row read, so status / byte counts written meanwhile are not sent back stale."""
        d = await self.raw(rid)
        for attempt in (0, 1):
            cp = d.get("custom_properties")
            cp = dict(cp) if isinstance(cp, dict) else {}
            st = str(cp.get("status") or "scheduled").lower()
            if only_scheduled and st != "scheduled":
                return False
            z = cp.get("zapp")
            z = z if isinstance(z, dict) else {}
            if kid:
                now = time.time()
                s0, e0 = _ts(d.get("start_time")), _ts(d.get("end_time"))
                if st in FINISHED or st == "failed" or (e0 is not None and e0 <= now):
                    raise DvrError(409, "recording finished: Dispatcharr does not allow changes", "finished")
                if st == "recording" or (s0 is not None and s0 <= now):
                    raise DvrError(409, "recording in progress: change it after it ends", "recording")
                if all(z.get(k) == v for k, v in zapp.items()):
                    row = normalize(d)
                    self._put_row(rid, row)
                    return row  # already so: no write
            prog = isinstance(cp.get("program"), dict)
            cached = time.monotonic() - self.offs[0] < OFFS_TTL
            pre, post = await self.offsets() if prog else (0, 0)
            if prog and not cached and attempt == 0:
                d = await self.raw(rid)  # time passed on a Dispatcharr read: build from a fresh row
                continue
            break
        for k in SERVER_KEYS:
            cp.pop(k, None)
        cp["zapp"] = {**z, **zapp}
        if extra:
            cp.update(extra)
        body = {"custom_properties": cp}
        if pre or post:
            s0, e0 = _ts(d.get("start_time")), _ts(d.get("end_time"))
            if s0 is not None and e0 is not None:
                body["start_time"], body["end_time"] = iso(s0 + pre), iso(e0 - post)
        r = await self.dc.patch(self._base(rid), json=body, timeout=TIMEOUT)
        check(r, "change")
        try:
            row = normalize(r.json())
        except Exception:
            row = None
        self._put_row(rid, row, zapp.get("kid_ok") is False)
        await self._done()
        return row

    def _put_row(self, rid, row, unkid=False):
        """dev105: the written row into the cached list at once (new list object: memos follow), so a kid mark
        taken away holds even when the re-read after the write fails. No row in the answer + a kid mark taken
        away: the cached row loses kid_ok."""
        if self.rows is None:
            return
        if row is None:
            if unkid:
                self.rows = [{**r, "kid_ok": False} if r["id"] == rid else r for r in self.rows]
            return
        self.rows = [row if r["id"] == rid else r for r in self.rows]

    async def move_start(self, rid: int, start: int) -> bool:
        """Guard defer: start moved forward, only while still scheduled (Dispatcharr ignores a start change once
        recording). False = not moved (already recording / finished)."""
        d = await self.raw(rid)
        cp = d.get("custom_properties") if isinstance(d.get("custom_properties"), dict) else {}
        st = str(cp.get("status") or "scheduled").lower()
        if st != "scheduled":
            return False
        r = await self.dc.patch(self._base(rid), json={"start_time": iso(start)}, timeout=TIMEOUT)
        check(r, "change")
        await self._done()
        return True

    # ---------- series rules (dev103, S7) ----------
    # Dispatcharr keeps its rules as one list in its DVR settings: no id, no enabled flag. A rule is addressed by
    # (tvg_id, title[, epg_source_id]); DELETE series-rules/?tvg_id=&title= removes it AND every future row
    # (start >= now) whose custom_properties.program has that tvg_id + title (hand recordings included).
    async def _rules_fetch(self) -> list:
        d = await self.dc.get_json(RULES)
        rs = d.get("rules") if isinstance(d, dict) else d
        return [r for r in (rs if isinstance(rs, list) else []) if isinstance(r, dict)][:RULES_MAX]

    async def rules_raw(self, fresh: bool = False) -> list:
        """Dispatcharr's rules (raw dicts), cached TTL s like the recordings list; fresh = read now."""
        if not fresh and self.rraw is not None and time.monotonic() - self.rfetched < self.ttl:
            return self.rraw
        async with self.rlock:
            if not fresh and self.rraw is not None and time.monotonic() - self.rfetched < self.ttl:
                return self.rraw
            self.rraw = await self._rules_fetch()
            self.rfetched = time.monotonic()
            return self.rraw

    def rules_warm(self):
        """Guide requests: the rules memo (guide header) is read again in the background at most every RULE_WARM s.
        Never awaited: the guide answers from the memo it has."""
        if self.rtask is not None and not self.rtask.done():
            return
        if self.rraw is not None and time.monotonic() - self.rfetched < RULE_WARM:
            return

        async def go():
            try:
                await self.rules_raw(fresh=True)
            except Exception as e:
                self.rfetched = time.monotonic()  # down: try again in RULE_WARM s, not on every guide read
                log.debug("series rules read: %s", type(e).__name__)
        try:
            self.rtask = asyncio.get_running_loop().create_task(go())
        except RuntimeError:
            pass

    def rule_marks(self):
        """(json, tag, more) of [[title, ch or 0, id, mode, title_mode], ...] for the guide's "Record series" / "Stop
        recording series" (header X-Zapp-Dvr-Rules), memo per rules list; None before the first read. dev105: cut at
        RULE_BYTES; more = the whole list's tag when cut (the UI then reads GET /api/dvr/rules once per tag), else
        ""; tag is always the whole list's (ETag)."""
        rs = self.rraw
        if rs is None:
            return None
        if self.rmk[0] is rs:
            return self.rmk[1]
        m = [[r["title"], r["ch"] or 0, r["id"], r["mode"], r["title_mode"]] for r in (norm_rule(x) for x in rs)
             if r["title"]][:RULES_MAX]
        full = json.dumps(m, separators=(",", ":"))  # ASCII only (\u escapes): safe in a header
        tag = hashlib.blake2b(full.encode(), digest_size=6).hexdigest() if m else "r0"
        j, more = full, ""
        if len(full) > RULE_BYTES:
            parts, n = [], 2
            for x in m:
                t = json.dumps(x, separators=(",", ":"))
                if n + len(t) + 1 > RULE_BYTES:
                    break
                parts.append(t)
                n += len(t) + 1
            j, more = "[" + ",".join(parts) + "]", tag
        self.rmk = (rs, (j, tag, more))
        return self.rmk[1]

    async def rules(self, chans=None) -> list:
        """Normalized rules with counts from the cached recordings list (upcoming: scheduled / recording, done:
        finished). chans: {channel id: {name, tvg_id}} (Zapp's channel list) for names and tvg-scoped counts."""
        raw = await self.rules_raw()
        try:
            rows = await self.list()
        except Exception:
            rows = []
        chans = chans or {}
        out = []
        for x in raw:
            r = norm_rule(x)
            if r is None:
                continue
            chs = {r["ch"]} if r["ch"] else ({cid for cid, c in chans.items() if c.get("tvg_id") == r["tvg_id"]}
                                             if r["tvg_id"] else None)
            up = done = 0
            for row in rows:
                if (chs is None or row["ch"] in chs) and title_match(r, row["title"]):
                    if row["status"] in ACTIVE:
                        up += 1
                    else:
                        done += 1
            cid = r["ch"] or (min(chs) if chs else None)
            c = chans.get(cid) if cid else None
            out.append({**r, "channel": _str((c or {}).get("name"), 120) if c else "", "upcoming": up,
                        "recorded": done})
        return out

    def _rules_done(self):
        self.invalidate()
        self.rfetched = float("-inf")

    async def rule_preview(self, title: str, title_mode: str, mode: str, tvg_id: str) -> dict:
        body = {"title": title, "title_mode": title_mode, "mode": mode, "limit": PREVIEW_LIMIT}
        if tvg_id:
            body["tvg_id"] = tvg_id
        r = await self.dc.post(RULES + "preview/", json=body, timeout=TIMEOUT)
        rule_check(r, "preview")
        d = r.json() if callable(getattr(r, "json", None)) else {}
        d = d if isinstance(d, dict) else {}
        ms = [m for m in (d.get("matches") or []) if isinstance(m, dict)]
        now = time.time()
        nxt = []
        for m in ms:
            s, e = _ts(m.get("start_time")), _ts(m.get("end_time"))
            if s is None or e is None or e <= now:
                continue
            nxt.append({"title": _str(m.get("title"), 200), "sub": _str(m.get("sub_title"), 200), "start": s, "end": e,
                        "new": m.get("is_new") is True})
            if len(nxt) >= 3:
                break
        total = _int(d.get("total"))
        total = len(ms) if total is None else total
        st = d.get("status") if isinstance(d.get("status"), str) else ""
        return {"count": total, "more": total >= PREVIEW_LIMIT * 4, "next": nxt,
                "epg": d.get("epg_found") is not False and st not in ("no_epg_match", "no_channel_for_epg"),
                "status": st[:40]}

    async def rule_evaluate(self, tvg_id: str = "") -> int:
        """Dispatcharr evaluates (synchronously) and creates the rows; Zapp's list is read again after. -> rows made."""
        r = await self.dc.post(RULES + "evaluate/", json={"tvg_id": tvg_id} if tvg_id else {}, timeout=EVAL_TIMEOUT)
        rule_check(r, "evaluate")
        try:
            d = r.json()
        except Exception:
            d = {}
        self.invalidate()
        return _int(d.get("scheduled") if isinstance(d, dict) else None) or 0

    async def rule_create(self, title: str, title_mode: str, mode: str, ch: int | None, tvg_id: str) -> dict:
        """Dedupe first: the same title (case-insensitive) + mode + title_mode on the same scope = that rule, nothing
        sent. Same title + scope, other mode = Dispatcharr updates it in place (its upsert key is tvg_id + title, so
        the existing spelling is reused). Then evaluate (Dispatcharr does not on create, on purpose: race)."""
        async with self.rclock:
            raw = await self.rules_raw(fresh=True)
            same = None
            for x in raw:
                r = norm_rule(x)
                if r and r["tvg_id"] == tvg_id and (r["ch"] or None) == (ch or None) \
                        and r["title"].casefold() == title.casefold() and not x.get("description"):
                    same = (x, r)
                    break
            if same and same[1]["mode"] == mode and same[1]["title_mode"] == title_mode:
                return {"rule": same[1], "existing": True, "updated": False, "scheduled": 0, "evaluated": False}
            body = {"title": same[0].get("title") if same else title, "title_mode": title_mode, "mode": mode,
                    "tvg_id": tvg_id}
            if ch:
                body["channel_id"] = int(ch)
            if same and same[0].get("epg_source_id") is not None:
                body["epg_source_id"] = same[0]["epg_source_id"]
            r = await self.dc.post(RULES, json=body, timeout=TIMEOUT)
            rule_check(r, "series rule")
            self._rules_done()
            rule = norm_rule({**body, "channel_id": ch} if ch else body)
            log.info("dvr: series rule %s (%s, %s) %s", rule["id"], mode, title_mode, "updated" if same else "added")
            n, ok = 0, True
            try:
                n = await self.rule_evaluate(tvg_id)
            except Exception as e:  # the rule is saved: Dispatcharr evaluates again after every EPG refresh
                ok = False
                log.warning("dvr: series rule evaluate: %s", getattr(e, "msg", type(e).__name__))
            await self._done()
            self.rfetched = float("-inf")
            return {"rule": rule, "existing": False, "updated": bool(same), "scheduled": n, "evaluated": ok}

    async def rule_delete(self, rid: str, upcoming: bool = True) -> dict:
        """Remove one rule. Dispatcharr's DELETE also removes every future row of that title (+ tvg_id): Zapp reads
        them first and puts back the ones it must keep (made by hand in Zapp: always; the rule's own: when
        upcoming is False), same channel / times / properties. Running and finished rows are never touched."""
        async with self.rclock:
            raw = await self.rules_raw(fresh=True)
            hit = next((x for x in raw if (norm_rule(x) or {}).get("id") == rid), None)
            if hit is None:
                raise DvrError(404, "series rule not found")
            tvg, title = str(hit.get("tvg_id") or "").strip(), str(hit.get("title") or "")
            if not title.strip():
                # a description-only rule (Dispatcharr UI): its DELETE has no title filter and would remove EVERY
                # future recording (of that tvg_id, or all of them): never from Zapp
                raise DvrError(400, "remove this rule in Dispatcharr")
            src =hit.get("epg_source_id") if _int(hit.get("epg_source_id")) else None
            d = await self.dc.get_json(PATH)
            d = d.get("results") if isinstance(d, dict) else d
            now = time.time()
            keep = []
            for row in (d if isinstance(d, list) else []):
                if not isinstance(row, dict):
                    continue
                cp = row.get("custom_properties") if isinstance(row.get("custom_properties"), dict) else {}
                pg = cp.get("program") if isinstance(cp.get("program"), dict) else {}
                s = _ts(row.get("start_time"))
                if s is None or s < now or pg.get("title") != title or (tvg and str(pg.get("tvg_id") or "") != tvg):
                    continue
                if src is not None and pg.get("epg_source_id") not in (None, src):
                    continue
                z = cp.get("zapp") if isinstance(cp.get("zapp"), dict) else {}
                if z.get("skipped"):
                    continue  # a guard-skipped row (stopped, hidden): never put back (it would record as new)
                if is_hand(cp) or not upcoming:  # dev105: the flag, not any zapp dict (kid marks are no hand)
                    keep.append(row)
            q = {"tvg_id": tvg, "title": title}
            if src is not None:
                q["epg_source_id"] = src
            err = None
            try:
                r = await self.dc.delete(RULES, params=q, timeout=TIMEOUT)
                rule_check(r, "delete")
                try:
                    removed = _int(r.json().get("removed")) or 0
                except Exception:
                    removed = 0
            except Exception as e:
                # timeout / refusal: the DELETE may have run anyway. Put back only the kept rows that are gone now
                # (none when the list cannot be read: never a duplicate), then report the error.
                err, removed = e, 0
                keep = await self._gone(keep)
            back = 0
            for row in keep:
                try:
                    if await self._restore(row):
                        back += 1
                except Exception as e:
                    log.warning("dvr: series rule delete: row %s not put back: %s", row.get("id"), type(e).__name__)
            self._rules_done()
            await self._done()
            self.rfetched = float("-inf")
            if err is not None:
                if back:
                    log.warning("dvr: series rule delete failed (%s); %d kept row(s) put back", type(err).__name__,
                                back)
                raise err
            log.info("dvr: series rule %s removed (%d upcoming removed, %d kept)", rid, max(0, removed - back), back)
            return {"removed": max(0, removed - back), "kept": back, "lost": len(keep) - back}

    async def _gone(self, rows: list) -> list:
        """The rows of `rows` no longer in Dispatcharr's list ([] when the list cannot be read)."""
        if not rows:
            return []
        try:
            d = await self.dc.get_json(PATH)
        except Exception as e:
            log.warning("dvr: series rule delete: list re-read failed (%s): nothing put back", type(e).__name__)
            return []
        d = d.get("results") if isinstance(d, dict) else d
        if not isinstance(d, list):
            return []
        ids = {x.get("id") for x in d if isinstance(x, dict)}
        return [r for r in rows if r.get("id") not in ids]

    async def _restore(self, row: dict) -> bool:
        """Create a deleted future row again. EPG-based rows get their programme times back (Dispatcharr adds its
        pre / post offsets to those again, so the window comes out as before)."""
        cp = {k: v for k, v in (row.get("custom_properties") or {}).items() if k not in SERVER_KEYS and k != "status"}
        pg = cp.get("program") if isinstance(cp.get("program"), dict) else None
        s, e = _ts(row.get("start_time")), _ts(row.get("end_time"))
        if pg:
            ps, pe = _ts(pg.get("start_time")), _ts(pg.get("end_time"))
            if ps is not None and pe is not None and pe > ps:
                s, e = ps, pe
        ch = row.get("channel")
        ch = ch.get("id") if isinstance(ch, dict) else ch
        if s is None or e is None or e <= time.time() or _int(ch) is None:
            return False
        r = await self.dc.post(PATH, json={"channel": int(ch), "start_time": iso(s), "end_time": iso(e),
                                           "custom_properties": cp}, timeout=TIMEOUT)
        return 200 <= r.status_code < 300


RULES = "/api/channels/series-rules/"
RULES_MAX = 200
RULE_WARM = 60.0  # s between background rule reads triggered by guide requests
PREVIEW_LIMIT = 25  # Dispatcharr counts up to 4x this (100) before its "new" filter
EVAL_TIMEOUT = 30
TITLE_MODES = ("exact", "contains")
MODES = ("new", "all")


def rule_id(tvg_id, title, src=None) -> str:
    """A rule's Zapp id: Dispatcharr has none (its upsert / delete key is tvg_id + title [+ epg_source_id])."""
    k = f"{tvg_id or ''}\x1f{title or ''}\x1f{src or ''}"
    return hashlib.blake2b(k.encode(), digest_size=6).hexdigest()


def norm_rule(x) -> dict | None:
    """One Dispatcharr rule -> {id, title, title_mode, mode, ch, tvg_id, desc}. Rules made in Dispatcharr's UI may
    match a description only (title ""): shown by that text, desc true."""
    if not isinstance(x, dict):
        return None
    title, desc = _str(x.get("title"), 200), _str(x.get("description"), 200)
    if not title and not desc:
        return None
    tm = str(x.get("title_mode") or "exact").lower()
    mode = str(x.get("mode") or "all").lower()
    src = x.get("epg_source_id") if _int(x.get("epg_source_id")) else None
    tvg = str(x.get("tvg_id") or "").strip()[:200]
    return {"id": rule_id(tvg, x.get("title") or "", src), "title": title or desc, "desc": not title and bool(desc),
            "title_mode": tm if tm in ("exact", "contains", "search", "regex") else "exact",
            "mode": mode if mode in MODES else "all", "ch": _int(x.get("channel_id")) or None, "tvg_id": tvg}


def title_match(rule: dict, title: str) -> bool:
    """A recording's title against a rule (counts only: exact = case-insensitive equal, else contains)."""
    if rule.get("desc") or not title:
        return False
    a, b = rule["title"].casefold(), title.casefold()
    return a == b if rule["title_mode"] == "exact" else a in b


def rule_check(r, what: str):
    """Like check() for the rule routes: Dispatcharr's 400 texts are only passed on when known safe."""
    c = r.status_code
    if 200 <= c < 300:
        return
    if c == 404:
        raise DvrError(404, "series rule not found")
    if 400 <= c < 500:
        try:
            txt = json_text(r.json()).lower()
        except Exception:
            txt = ""
        if "invalid title pattern" in txt or "invalid search pattern" in txt:
            raise DvrError(400, "title pattern not valid")
        if "channel_id does not exist" in txt:
            raise DvrError(400, "channel not found")
        raise DvrError(400, f"Dispatcharr refused the {what}")
    raise DvrError(502, "dispatcharr unavailable")
