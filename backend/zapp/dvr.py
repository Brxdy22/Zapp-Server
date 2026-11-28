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
the recordings folder is not mounted into Zapp on purpose: API only)."""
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
FINISHED = ("completed", "stopped", "interrupted")  # with a file: playable (dev99)
SERVER_KEYS = ("file_path", "_hls_dir", "file_name", "file_url", "output_file_url")  # Dispatcharr-owned, never sent
PROG_KEYS = {"id": 0, "title": 300, "sub_title": 300, "description": 2000, "start_time": 40, "end_time": 40,
             "tvg_id": 200}
TIMEOUT = 10


class DvrError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status
        self.msg = msg


def iso(t: int) -> str:
    """epoch s -> ISO UTC (what Dispatcharr's DRF DateTimeField reads)."""
    return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_program(p) -> dict | None:
    """The guide's programme for an EPG-based recording: known keys only, strings capped, None when unusable."""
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
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return int(t.timestamp())


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _str(v, n=300):
    return v.strip()[:n] if isinstance(v, str) else ""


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
        "kid_ok": isinstance(z, dict) and z.get("kid_ok") is True,
        "play": play,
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
        self.ok = False  # the last list read worked (the UI shows DVR actions only then)
        self.mk = (None, None)  # (rows, (header json, etag tag)) guide markers memo
        self.clock = asyncio.Lock()  # dev98: one create at a time (a double click cannot make two recordings)
        self.ix = (None, {})  # dev99: (rows, {id: row}) lookup memo per list

    def invalidate(self):
        """Drop the cached list (call after every Zapp write)."""
        self.fetched = float("-inf")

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
            try:
                self.rows = await self._fetch()
                self.ok = True
            except Exception as e:
                self.ok = False
                if self.rows is None:
                    raise
                log.warning("recordings refresh failed: %s", type(e).__name__)
            self.fetched = time.monotonic()
            return self.rows

    async def get(self, rid: int):
        """dev99: one normalized row by id from the cached list (playback, kid check), None when not in it."""
        rows = await self.list()
        if self.ix[0] is not rows:
            self.ix = (rows, {r["id"]: r for r in rows})
        return self.ix[1].get(rid)

    def free_gb(self):
        try:
            return round(shutil.disk_usage(self.disk).free / GB, 1)
        except OSError:
            return None

    async def body(self, kid: bool) -> dict:
        rows = await self.list()
        if kid:
            rows = [r for r in rows if r["kid_ok"]]
            return {"items": rows, "counts": counts(rows)}
        # dev100: the Recordings page header (disk free); kid profiles never see disk facts
        return {"items": rows, "counts": counts(rows), "free_gb": await asyncio.to_thread(self.free_gb)}

    async def status(self) -> dict:
        rows = await self.list()
        c = counts(rows)
        free = await asyncio.to_thread(self.free_gb)
        return {"count": c["total"], "recording": c["recording"], "scheduled": c["scheduled"], "free_gb": free,
                "disk": self.disk_src}

    # ---------- guide markers (dev97) ----------
    def marks(self):
        """(json, tag) of [[ch, start, end, id, 1 if recording else 0], ...] for scheduled / recording rows, from the
        cached list only (never fetches); memo per list object. None: no usable list (DVR unreachable)."""
        rows = self.rows
        if rows is None or not self.ok:
            return None
        if self.mk[0] is rows:
            return self.mk[1]
        m = [[r["ch"], r["start"], r["end"], r["id"], 1 if r["status"] == "recording" else 0] for r in rows
             if r["status"] in ACTIVE and r["ch"] and r["start"] is not None and r["end"] is not None][:200]
        j = json.dumps(m, separators=(",", ":"))
        tag = hashlib.blake2b(j.encode(), digest_size=6).hexdigest() if m else ""
        self.mk = (rows, (j, tag))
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
        cp = {"zapp": {"kid_ok": bool(kid_ok)}}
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

    async def tag(self, rid: int, extra: dict | None = None, only_scheduled: bool = False, **zapp):
        """Merge keys into custom_properties.zapp (and `extra` top-level keys) without touching the others:
        read-modify-write. Server-owned keys are left out (Dispatcharr keeps its own). only_scheduled: False (no
        write) when the recording is no longer scheduled."""
        d = await self.raw(rid)
        cp = d.get("custom_properties")
        cp = dict(cp) if isinstance(cp, dict) else {}
        if only_scheduled and str(cp.get("status") or "scheduled").lower() != "scheduled":
            return False
        for k in SERVER_KEYS:
            cp.pop(k, None)
        z = cp.get("zapp")
        cp["zapp"] = {**(z if isinstance(z, dict) else {}), **zapp}
        if extra:
            cp.update(extra)
        r = await self.dc.patch(self._base(rid), json={"custom_properties": cp}, timeout=TIMEOUT)
        check(r, "change")
        try:
            row = normalize(r.json())
        except Exception:
            row = None
        await self._done()
        return row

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
