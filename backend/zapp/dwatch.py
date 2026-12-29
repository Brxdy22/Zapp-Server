"""Dispatcharr change watch: ONE sync between Dispatcharr and Zapp. Picks up changes made on the Dispatcharr
server within seconds (channels, EPG, App Data) or minutes (M3U accounts, VOD titles) and runs the heavy work
only for the part that changed.

Part registry (PARTS): name -> how often it looks, what its signal is, what a change runs.
  fast parts, every check (auto: every AUTO s), under the check lock (also the browser's POST /api/sync):
    ch    /api/channels/channels/summary/  hash (~70 KB)      -> channels.refresh + guide.refresh
          (+ /api/channels/profiles/ while Settings channelProfile picks one: membership edits count, 1.1)
    epg   /api/epg/sources/ state hash (~1 KB)                -> guide.refresh
    app   App Data value (sync.FavSync.peek)                  -> FavSync.run (favourites, AerioTV progress)
  slow parts, only from the loop (never on a request), in their own task so a check never waits for them:
    acct  /api/m3u/accounts/ hash of (id, status, updated_at, is_active, limits), every ACCT_EVERY s
          -> feeds sources.py its limits / hosts (no own polling then) and arms the VOD probe
    vod   (count, newest id) of movies and series: page_size=1, ordering=-created_at (two tiny GETs whose cost
          is Dispatcharr's count query, ~0.2-0.35 s each). Armed (account change): every VOD_SETTLE s until the
          accounts are not busy and two probes in a row match (settled), then the changed kind is rebuilt
          (catalog.reindex). Unarmed: every VOD_EVERY s while Zapp is in use.
          Titles only moved between categories leave (count, newest id) alone: each probe also recounts a few
          categories (catalog.cats_moved); the same difference twice rebuilds that kind.
The first slow check waits START_DELAY s after start (the catalog's own start delay): no extra startup fetch.
acct / vod keep their last applied signal in meta (SIG + part), so the first check after a restart or after idle
compares with it and catches changes made while Zapp was down or idle. Fast parts: the first check after start
only takes the hashes (their caches have their own TTLs); after idle they compare with the hashes in memory.
Settings "Rebuild index" is sync(force=True): the same entry, the same catalog builds. dev77: the Settings sync
panel's "Sync now" is sync(now=True): the fast parts now and the slow ones made due now (at most once per
NOW_GAP s); parts() answers its lazy call (per part: last checked / last changed, remap counts).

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
SIG = "dwatch.sig."  # meta key prefix: last applied signal of a slow part (acct, vod)
ACCTS = "/api/m3u/accounts/"
ACCT_EVERY = 60.0  # s between account checks (~0.25 s / ~550 KB on Dispatcharr, mostly channel groups)
ACCT_BUSY = ("fetching", "parsing")
VOD_PATHS = {"movie": "/api/vod/movies/", "series": "/api/vod/series/"}
VOD_SETTLE = 120.0  # s between VOD probes while armed / a change is not settled yet
VOD_EVERY = 1800.0  # s between VOD probes otherwise (only while Zapp is in use)
ARM_HOLD = 600.0  # s an account change keeps the VOD probe armed at least (the VOD refresh starts after it)
START_DELAY = 60.0  # s after start before the first slow check (catalog start delay)
NOW_GAP = 30.0  # s between two "Sync now" runs of the slow parts (the VOD probe costs Dispatcharr ~0.5 s)
PANEL = ("ch", "epg", "app", "acct", "movie", "series")  # Settings sync panel rows (dev77)
PARTS = {  # name -> (fast: every check | slow: own schedule, what a change runs)
    "ch": ("fast", "channels.refresh + guide.refresh"),
    "epg": ("fast", "guide.refresh"),
    "app": ("fast", "FavSync.run"),
    "acct": ("slow", "sources limits + arm vod"),
    "vod": ("slow", "catalog.reindex of the changed kind"),
}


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


def acct_sig(accts) -> tuple:
    """(hash of the M3U accounts' state, busy: one is refreshing). Viewer counts and messages are left out."""
    rows, busy = [], False
    for a in accts if isinstance(accts, list) else ():
        if not isinstance(a, dict):
            continue
        busy = busy or str(a.get("status") or "").lower() in ACCT_BUSY
        profs = sorted((p.get("id"), p.get("is_active"), p.get("max_streams"))
                       for p in a.get("profiles") or () if isinstance(p, dict))
        rows.append((a.get("id"), a.get("status"), a.get("updated_at"), a.get("is_active"), a.get("max_streams"),
                     a.get("enable_vod"), profs))
    return _h(json.dumps(sorted(rows, key=str), default=str).encode()), busy


def vod_sig(d) -> list | None:
    """[count, newest id] of a VOD list answer (page_size=1, newest first); None if unusable."""
    if not isinstance(d, dict) or not isinstance(d.get("count"), int):
        return None
    res = d.get("results") or [{}]
    return [d["count"], res[0].get("id") if isinstance(res[0], dict) else None]


class DWatch:
    def __init__(self, dc, conn, channels=None, guide=None, sync=None, sources=None, catalogs=None):
        self.dc = dc
        self.conn = conn
        self.channels = channels
        self.guide = guide
        self.favs = sync  # sync.FavSync (App Data part)
        self.sources = sources  # sources.Sources: account limits / hosts come from the acct part
        self.catalogs = catalogs or {}  # kind -> catalog.Catalog (vod part)
        self.mode = self._load()
        self.stored = {p: self._load_sig(p) for p in ("acct", "vod")}  # last applied slow signals
        if not isinstance(self.stored["vod"], dict):
            self.stored["vod"] = {}
        self.due = {"acct": time.monotonic() + START_DELAY, "vod": time.monotonic() + START_DELAY}
        self.armed = 0.0  # monotonic time the VOD probe was armed (0 = not armed)
        self.prev = None  # last VOD probe {kind: [count, newest id]}
        self.moved = {}  # kind -> category sizes that differed at the last probe
        self.acct_busy = False
        self.slow = {"acct": 0.0, "vod": 0.0, "ms": 0, "pending": [], "error": ""}  # status (checked at, probe ms)
        self.sfails = 0
        self._slow_task = None
        self._daily_task = None  # probe after a daily rebuild (daily())
        self._slow_lock = asyncio.Lock()
        self.sigs = {}  # part -> hash of the last check
        self.rev = 0  # channels / guide changed (frontend refetches)
        self.vrev = 0  # a movie / series index build finished (web + TV refetch lists and rows: stale ids vanish)
        self.vmv = 0  # a build (or an episode relink) moved user rows to new ids (saved marks reload)
        self.checked = 0.0  # last finished check (ok or not)
        self.ok_at = 0.0  # last successful check: Zapp matches Dispatcharr as of then
        self.changed_at = 0.0  # last change pulled in
        self.part = {p: [0.0, 0.0] for p in PANEL}  # part -> [last checked, last changed] (Unix s; panel only)
        self.mv_at = self._mv_at()  # last time a build moved user rows to new ids (web: lastEp keys follow, dev77)
        self.now_at = 0.0  # monotonic time of the last "Sync now" slow run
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

    def _mv_at(self) -> float:
        try:
            r = self.conn.execute("SELECT max(at) FROM vod_remap WHERE new IS NOT NULL").fetchone()
            return float(r[0] or 0) if r else 0.0
        except Exception:
            return 0.0

    def _mark(self, part, changed=False, now=None):
        now = now or time.time()
        p = self.part.get(part)
        if p is not None:
            p[0] = now
            if changed:
                p[1] = now

    def _load_sig(self, part):
        try:
            row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (SIG + part,)).fetchone()
            return json.loads(row[0]) if row else None
        except Exception:
            return None

    def _save_sig(self, part, value):
        self.stored[part] = value
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (SIG + part, json.dumps(value)))
        self.conn.commit()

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
                "error": self.error, "rev": self.rev, "every": interval(self.mode),
                "vod": {"checked": self.slow["vod"], "accounts": self.slow["acct"], "ms": self.slow["ms"],
                        "armed": bool(self.armed), "pending": list(self.slow["pending"]), "error": self.slow["error"],
                        "rev": self.vrev, "mv": self.vmv, "mvat": self.mv_at}}

    # --- one check ---
    async def _get(self, path) -> bytes:
        r = await self.dc.get(path, timeout=TIMEOUT)
        r.raise_for_status()
        return r.content

    async def check(self) -> bool:
        """Look for changes, pull what changed. True when something changed. Raises on a failed call."""
        async with self._lock:
            ch = await self._get("/api/channels/channels/summary/")
            if type(getattr(self.channels, "profile", "all")) is int:  # 1.1: profile membership edits count too
                ch += b"|" + await self._get("/api/channels/profiles/")
            ch = _h(ch)
            ep = epg_sig(json.loads(await self._get("/api/epg/sources/")))
            ad = await self.favs.peek() if self.favs is not None else None
            first = not self.sigs
            old = dict(self.sigs)
            self.sigs["ch"] = ch
            if ep is not None:
                self.sigs["epg"] = ep
            if ad is not None:
                self.sigs["app"] = ad
            now = time.time()
            if first:
                for p in ("ch", "epg") + (("app",) if ad is not None else ()):
                    self._mark(p, now=now)
                return False
            ch_new = old.get("ch") != ch
            epg_new = ep is not None and old.get("epg") not in (None, ep)
            app_new = ad is not None and ad != self.favs.seen
            self._mark("ch", ch_new, now)
            self._mark("epg", epg_new, now)
            if ad is not None:
                self._mark("app", app_new, now)
            if ch_new and self.channels is not None:
                await self.channels.refresh()
            if (ch_new or epg_new) and self.guide is not None:
                await self.guide.refresh()
            if app_new:
                await self.favs.run()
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

    # --- slow parts: M3U accounts + VOD titles (loop only, own task) ---
    def vod_built(self, moved=False):
        """catalog / shows hooks (main.py): an index build finished (moved: user rows got new ids). The status
        carries both counters, so open pages refetch on their normal status poll (no request of their own)."""
        if moved:
            self.vmv += 1
            self.mv_at = time.time()
        else:
            self.vrev += 1

    def arm(self):
        """Something hints at a VOD change (an account changed; a details / play 404, backstop.py): probe soon,
        settle."""
        self.armed = time.monotonic()
        self.prev = None  # an older probe does not count towards settling
        self.due["vod"] = min(self.due["vod"], time.monotonic() + 1)

    async def acct_part(self):
        """Account check: feeds sources.py and arms the VOD probe on a change (also one made while away)."""
        accts = json.loads(await self._get(ACCTS))
        if self.sources is not None:
            self.sources.take(accts)
        sig, self.acct_busy = acct_sig(accts)
        self.slow["acct"] = time.time()
        old = self.stored["acct"]
        self._mark("acct", sig != old and old is not None)
        if sig != old:
            self._save_sig("acct", sig)
            if old is not None:
                log.info("[DWATCH] M3U accounts changed%s: VOD probe armed", " (refreshing)" if self.acct_busy else "")
                self.arm()

    async def _vprobe(self, kind):
        r = await self.dc.get(VOD_PATHS[kind], params={"page": 1, "page_size": 1, "ordering": "-created_at"},
                              timeout=TIMEOUT)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return vod_sig(r.json())

    async def probe(self) -> dict:
        """{kind: [count, newest id]} of the kinds Dispatcharr answers for."""
        t0 = time.perf_counter()
        sigs = await asyncio.gather(*(self._vprobe(k) for k in self.catalogs))
        self.slow["ms"] = round((time.perf_counter() - t0) * 1000)
        self.slow["vod"] = time.time()
        for k, s in zip(self.catalogs, sigs):
            if s is not None:
                self._mark(k, now=self.slow["vod"])
        return {k: s for k, s in zip(self.catalogs, sigs) if s is not None}

    def _local(self, kind, sig) -> bool:
        """No stored signal yet (first dev74 start): does the built index already match Dispatcharr?"""
        c = self.catalogs[kind]
        if not c.ready:
            return True  # not built yet: the catalog's own start build covers it
        try:
            t = c.k.table
            n, has = c.db.execute(f"SELECT (SELECT count(*) FROM {t}), EXISTS(SELECT 1 FROM {t} WHERE id = ?)",
                                  (sig[1],)).fetchone()
            return n == sig[0] and bool(has)
        except Exception:
            return False

    async def vod_part(self) -> list:
        """VOD probe + settle; rebuilds the kinds whose signal changed once settled. Returns the kinds started."""
        cur = await self.probe()
        st = dict(self.stored["vod"])
        for k, s in cur.items():
            if k not in st and self._local(k, s):
                st[k] = s  # baseline
        diff = [k for k, s in cur.items() if st.get(k) != s]
        now = time.monotonic()
        settled = self.prev == cur and not self.acct_busy
        self.prev = cur
        started = []
        for k in cur:
            look = getattr(self.catalogs[k], "cats_moved", None)
            if look is None or k in diff:  # a new title / count change rebuilds anyway
                self.moved.pop(k, None)
                continue
            moved = await look()
            if not moved:
                self.moved.pop(k, None)
            elif moved == self.moved.get(k) and not self.acct_busy and self.catalogs[k].reindex():
                del self.moved[k]
                started.append(k)
                self._mark(k, True)
                log.info("[DWATCH] VOD categories changed: rebuilding %s", k)
            else:
                self.moved[k] = moved
        if diff and settled:
            for k in diff:
                if self.catalogs[k].reindex():
                    st[k] = cur[k]
                    started.append(k)
                    self._mark(k, True)
            diff = [k for k in diff if k not in started]  # a build already runs: try again next probe
            log.info("[DWATCH] VOD changed: rebuilding %s (probe %d ms)", ",".join(started) or "-", self.slow["ms"])
        if st != self.stored["vod"]:
            self._save_sig("vod", st)
        diff += [k for k in self.moved if k not in diff]  # seen once: look again soon
        self.slow["pending"] = diff
        if self.armed and settled and not diff and now - self.armed >= ARM_HOLD:
            self.armed = 0.0
        self.due["vod"] = now + (VOD_SETTLE if diff or self.armed else VOD_EVERY)
        return started

    async def slow_once(self, every=AUTO):
        """The due slow parts, one after the other (accounts first: they arm the probe)."""
        async with self._slow_lock:
            try:
                for name, part in (("acct", self.acct_part), ("vod", self.vod_part)):
                    if time.monotonic() >= self.due[name]:
                        if name == "acct":
                            self.due["acct"] = time.monotonic() + max(ACCT_EVERY, every)
                        await part()
                self.sfails, self.slow["error"] = 0, ""
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.sfails += 1
                self.slow["error"] = type(e).__name__
                wait = min(VOD_EVERY, ACCT_EVERY * 2 ** min(self.sfails, 6))
                for name in self.due:
                    self.due[name] = max(self.due[name], time.monotonic() + wait)
                if self.sfails in (1, 5) or self.sfails % 50 == 0:
                    log.warning("[DWATCH] slow check failed (%d): %s", self.sfails, self.slow["error"])

    def _slow_due(self) -> bool:
        now = time.monotonic()
        return any(now >= t for t in self.due.values()) and (self._slow_task is None or self._slow_task.done())

    async def _rebase(self, kinds):
        """After a forced rebuild: the probe now is what that build sees (no second build for it)."""
        async with self._slow_lock:
            try:
                cur = await self.probe()
            except Exception as e:
                log.info("[DWATCH] probe after rebuild: %s", type(e).__name__)
                return
            st = dict(self.stored["vod"])
            st.update({k: s for k, s in cur.items() if k in kinds})
            self.prev = cur
            self.slow["pending"] = [k for k in self.slow["pending"] if k not in kinds]
            self._save_sig("vod", st)
            self.due["vod"] = time.monotonic() + VOD_EVERY

    async def sync(self, parts="all", force=False, now=False) -> dict:
        """The one sync entry. force (Settings "Rebuild index"): rebuild the movie + series index now and refresh
        channels + guide on their next request; then probe to store what the build sees. Without force: one
        check of the fast parts now and the slow ones when due. now (Settings sync panel "Sync now"): the slow
        parts are due now too (accounts, VOD probe; a VOD change still settles), at most once per NOW_GAP s."""
        if now and not force and parts == "all":
            t = time.monotonic()
            if t - self.now_at >= NOW_GAP or not self.now_at:
                self.now_at = t
                self.due = {k: min(v, t) for k, v in self.due.items()}
        if not force:
            st = await self.run_once()
            if parts == "all" and self._slow_due():
                self._slow_task = asyncio.create_task(self.slow_once(interval(self.mode) or AUTO))
            return st
        started = [k for k, c in self.catalogs.items() if c.reindex()]
        if self.channels is not None:
            self.channels.fetched = 0  # stale: next request answers from cache and refreshes in the background
        if self.guide is not None:
            self.guide.fetched = 0
        if started and self.dc.down_since is None:
            self._slow_task = asyncio.create_task(self._rebase(started))
        log.info("[DWATCH] rebuild index (Settings): %s", ",".join(started) or "already running")
        return {"started": bool(started)}

    def parts(self, db=None) -> dict:
        """Settings sync panel (one lazy call when it opens): per part [last checked, last changed] (Unix s, 0 =
        not yet since start), the VOD probe / remap state. db: a read connection for two small counts."""
        out = {"parts": {p: {"checked": v[0], "changed": v[1]} for p, v in self.part.items()
                         if p not in ("movie", "series") or p in self.catalogs},
               "state": self.status()}
        rm = {}
        for k, c in self.catalogs.items():
            s = getattr(c, "remap_stat", None) or {}
            rm[k] = {x: s.get(x) for x in ("at", "stale", "mapped", "pending", "ambiguous", "nomatch", "ms")} if s else None
            if s.get("mapped") and (s.get("at") or 0) > out["parts"][k]["changed"]:
                out["parts"][k]["changed"] = s["at"]  # a build (Rebuild index, daily) moved ids: a change too
            out["parts"][k]["built"] = getattr(c, "built_at", 0.0)
            out["parts"][k]["building"] = bool(getattr(c, "build_task", None) and not c.build_task.done())
        out["remap"] = rm
        try:
            q = (db or self.conn).execute(
                "SELECT kind, sum(new IS NULL), sum(new IS NOT NULL) FROM vod_remap GROUP BY kind").fetchall()
            out["titles"] = {k: {"pending": p or 0, "moved": m or 0} for k, p, m in q}
        except Exception:
            out["titles"] = {}
        out["mvat"] = self.mv_at
        return out

    def daily(self, kind) -> bool:
        """catalog.ensure (BUILD_TTL passed): the daily safety-net rebuild of one kind, through the same entry as
        a VOD change: only while someone uses Zapp (else the catalog asks again on its next round), then the probe
        stores what that build sees. True when a build started."""
        c = self.catalogs.get(kind)
        if c is None or time.monotonic() - self.active > IDLE or getattr(self.dc, "down_since", None) is not None:
            return False
        if not c.reindex():
            return False
        log.info("[DWATCH] daily %s index rebuild", kind)
        self._daily_task = asyncio.create_task(self._rebase([kind]))
        return True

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
                if not self.fails and self._slow_due():  # Dispatcharr answers: accounts / VOD when due
                    self._slow_task = asyncio.create_task(self.slow_once(every))
                self._next = time.monotonic() + backoff(every, self.fails)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # never let the loop die
                log.warning("[DWATCH] loop: %s", type(e).__name__)
                await asyncio.sleep(30)

    async def close(self):
        for t in (self._task, self._slow_task, self._daily_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass
