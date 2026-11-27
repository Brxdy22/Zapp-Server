"""DVR recordings (stage S1, read-only): a thin proxy over Dispatcharr's GET /api/channels/recordings/.

Each row is normalized to {id, ch, title, sub, start, end, status, poster, progress, size, series, kid_ok}.
Nothing from Dispatcharr's server-owned keys (file_path, _hls_dir, file_name, file_url, output_file_url) or
any URL ever leaves this module: posters go through Zapp's own logo proxy (/api/logo/<id>).

One list cached TTL s for every caller (Recordings page, guide markers, Server tab later); invalidate() drops it
(later stages call it after every Zapp write). Kids: only rows an adult marked custom_properties.zapp.kid_ok.

Disk free: the recordings folder when Zapp can see it (DVR_DIR), else Zapp's data dir (same volume on this host;
the recordings folder is not mounted into Zapp on purpose: API only)."""
import asyncio
import datetime as dt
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
        # series-rule rows are created without a status: Dispatcharr treats them as scheduled until they start
        st = "scheduled" if start is not None and start > now else "unknown"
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
            except Exception as e:
                if self.rows is None:
                    raise
                log.warning("recordings refresh failed: %s", type(e).__name__)
            self.fetched = time.monotonic()
            return self.rows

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

    async def status(self) -> dict:
        rows = await self.list()
        c = counts(rows)
        free = await asyncio.to_thread(self.free_gb)
        return {"count": c["total"], "recording": c["recording"], "scheduled": c["scheduled"], "free_gb": free,
                "disk": self.disk_src}
