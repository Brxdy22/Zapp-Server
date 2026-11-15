"""Dispatcharr change watch: picks up changes made on the Dispatcharr server (channels, EPG, App Data
favourites / AerioTV progress) within seconds, and runs the heavy sync only when something changed.

One server-side loop for every viewer. Each check is three small GETs (one SQL query each on Dispatcharr):
  /api/channels/channels/summary/   effective id, uuid, name, number, group, logo, EPG of every channel (~70 KB)
  /api/epg/sources/                 updated_at / status per EPG source (~1 KB)
  App Data value (sync.FavSync.peek) favourites + AerioTV progress
A changed hash runs the matching heavy part: the full channel list + groups (channels.refresh) and the guide
grid (guide.refresh) for channels / EPG, the favourites merge (FavSync.run) for App Data. The first check
after start only takes the hashes (the caches have their own TTLs).

Mode (meta "dwatch.mode", Settings > Dispatcharr sync): auto (every AUTO s) | 1 | 5 | 15 | 60 (minutes) | off.
No Dispatcharr calls while nobody uses Zapp (no /api request for IDLE s) or while it is down; errors back off
(doubling, max BACKOFF_MAX s). rev bumps when channels or the guide changed: browsers refetch them."""
import asyncio
import hashlib
import json
import logging
import time

import httpx

log = logging.getLogger("zapp.dwatch")

MODES = ("auto", "1", "5", "15", "60", "off")
DEFAULT = "auto"
AUTO = 5.0  # s between checks in auto mode
IDLE = 600.0  # s without any /api request: stop checking until one comes
BACKOFF_MAX = 300.0
TIMEOUT = httpx.Timeout(10, connect=5)
EPG_BUSY = ("fetching", "parsing", "pending", "downloading")
KEY = "dwatch.mode"


def interval(mode: str) -> float | None:
    """Seconds between checks for a mode, None = off."""
    if mode == "off":
        return None
    return AUTO if mode == "auto" else int(mode) * 60.0


def backoff(base: float, fails: int) -> float:
    """Delay before the next check after `fails` failed ones in a row (0 = none)."""
    if fails <= 0:
        return base
    return max(base, min(BACKOFF_MAX, AUTO * 2 ** fails))


def _h(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def epg_sig(sources) -> str | None:
    """Hash of the EPG sources' state; None while one is refreshing (look again next check)."""
    if not isinstance(sources, list):
        return None
    rows = []
    for s in sources:
        if not isinstance(s, dict):
            continue
        if str(s.get("status") or "").lower() in EPG_BUSY:
            return None
        rows.append((s.get("id"), s.get("updated_at"), s.get("is_active")))
    return _h(json.dumps(sorted(rows, key=str)).encode())


class DWatch:
    def __init__(self, dc, conn, channels=None, guide=None, sync=None):
        self.dc = dc
        self.conn = conn
        self.channels = channels
        self.guide = guide
        self.sync = sync
        self.mode = self._load()
        self.sigs = {}  # part -> hash of the last check
        self.rev = 0  # channels / guide changed (frontend refetches)
        self.checked = 0.0  # last finished check (ok or not)
        self.ok_at = 0.0  # last successful check: Zapp matches Dispatcharr as of then
        self.changed_at = 0.0  # last change pulled in
        self.error = ""
        self.fails = 0
        self.active = time.monotonic()  # last /api request (main.py middleware)
        self._next = 0.0  # monotonic time of the next check
        self._wake = asyncio.Event()
        self._task = None
        self._lock = asyncio.Lock()

    # --- mode (meta table) ---
    def _load(self) -> str:
        try:
            row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (KEY,)).fetchone()
        except Exception:
            row = None
        return row[0] if row and row[0] in MODES else DEFAULT

    def set_mode(self, mode: str) -> bool:
        if mode not in MODES:
            return False
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (KEY, mode))
        self.conn.commit()
        self.mode = mode
        self.fails, self.error = 0, ""
        self._next = 0.0  # check at once in the new mode
        self._wake.set()
        return True

    def touch(self):
        """Any /api request: someone uses Zapp (cheap: one float). Wakes an idle loop."""
        now = time.monotonic()
        if now - self.active > IDLE:
            self._wake.set()
        self.active = now

    def status(self) -> dict:
        st = "off" if self.mode == "off" else "error" if self.fails else "ok" if self.ok_at else "idle"
        return {"mode": self.mode, "state": st, "checked": self.checked, "ok": self.ok_at, "changed": self.changed_at,
                "error": self.error, "rev": self.rev, "every": interval(self.mode)}

    # --- one check ---
    async def _get(self, path) -> bytes:
        r = await self.dc.get(path, timeout=TIMEOUT)
        r.raise_for_status()
        return r.content

    async def check(self) -> bool:
        """Look for changes, pull what changed. True when something changed. Raises on a failed call."""
        async with self._lock:
            ch = _h(await self._get("/api/channels/channels/summary/"))
            ep = epg_sig(json.loads(await self._get("/api/epg/sources/")))
            ad = await self.sync.peek() if self.sync is not None else None
            first = not self.sigs
            old = dict(self.sigs)
            self.sigs["ch"] = ch
            if ep is not None:
                self.sigs["epg"] = ep
            if ad is not None:
                self.sigs["app"] = ad
            if first:
                return False
            ch_new = old.get("ch") != ch
            epg_new = ep is not None and old.get("epg") not in (None, ep)
            app_new = ad is not None and ad != self.sync.seen
            if ch_new and self.channels is not None:
                await self.channels.refresh()
            if (ch_new or epg_new) and self.guide is not None:
                await self.guide.refresh()
            if app_new:
                await self.sync.run()
            if ch_new or epg_new:
                self.rev += 1
            if ch_new or epg_new or app_new:
                self.changed_at = time.time()
                log.info("[DWATCH] change: channels=%s epg=%s appdata=%s", ch_new, epg_new, app_new)
                return True
            return False

    async def run_once(self) -> dict:
        """One check now (the indicator's click, the loop); errors become status."""
        try:
            await self.check()
            self.fails, self.error, self.ok_at = 0, "", time.time()
        except Exception as e:
            self.fails += 1
            self.error = "Dispatcharr unreachable" if isinstance(e, httpx.TransportError) else (
                f"HTTP {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else type(e).__name__)
            if self.fails in (1, 5) or self.fails % 50 == 0:
                log.warning("[DWATCH] check failed (%d): %s", self.fails, self.error)
        self.checked = time.time()
        return self.status()

    # --- loop ---
    def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def _sleep(self, s):
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), s)
        except asyncio.TimeoutError:
            pass

    async def _loop(self):
        while True:
            try:
                every = interval(self.mode)
                now = time.monotonic()
                if every is None or now - self.active > IDLE:
                    await self._sleep(60)  # off / nobody here: no Dispatcharr calls (woken by a request / mode)
                    continue
                if self.dc.down_since is not None and self.fails:
                    every = max(every, 30.0)  # down: Dispatcharr's own probe brings it back
                if now < self._next:
                    await self._sleep(self._next - now)
                    continue
                await self.run_once()
                self._next = time.monotonic() + backoff(every, self.fails)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # never let the loop die
                log.warning("[DWATCH] loop: %s", type(e).__name__)
                await asyncio.sleep(30)

    async def close(self):
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
