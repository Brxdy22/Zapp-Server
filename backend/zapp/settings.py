"""User settings (Settings tab): one `settings` table, key -> JSON value, shared by every browser.
Unknown keys and bad values are dropped; missing keys fall back to DEFAULTS.
Also the Data/Server actions (reindex, TMDB refill, cache and history clears)."""
import asyncio
import json
import logging
import re

from .sources import ok_order

log = logging.getLogger("zapp.settings")

SCHEMA = "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)"

LATENCY = ("low", "normal", "safe")  # live delay presets, mapped to hls.js numbers by the frontend
# accent colour presets ("" = built-in blue); same list in frontend/src/c3-core.js ACCENTS
ACCENTS = ("", "teal", "green", "amber", "orange", "red", "pink", "violet")
DEFAULTS = {
    "maxTiles": 4,  # Live tiles cap: 1, 2 or 4 (layouts are 1, 2, 4)
    "liveLatency": "normal",
    "skipStep": 10,  # seconds, VOD + live DVR skip buttons
    "autoNext": True,  # play the next episode after a short countdown
    "guideWide": False,  # Live page: full-width player
    "providerOrder": [],  # VOD source order (account ids, first preferred); empty = auto-best (sources.py)
    "accent": "",  # UI accent colour preset
    "theme": "dark",  # UI theme: "dark" (default) or "light"
    "audioLang": "",  # preferred audio language (ISO 639 code), "" = source default
    "subLang": "",  # subtitles: "" off, "on" any track, or an ISO 639 code
    "subSize": "m",  # dev126: subtitle size s | m | l | xl (web cues, TV page-drawn + native subtitles)
    "subBg": True,  # dev126: dark box behind subtitles (False = outlined text)
    "trailers": True,  # dev81: title page trailer autoplay (web); kid profiles never
    "trailersTv": False,  # dev81: same on TV (html.tv), opt-in (second decoder + YouTube page on small devices)
    "epgOffsets": {},  # dev91: {EPG source id (str): minutes -720..720}, guide times shifted per source (guide.py)
    "dvrGuard": True,  # dev96: DVR slot guard watchdog on (off: dry run, log only; dvrslots.py)
    # dev96: {Dispatcharr M3U account id (str): real provider slots 1..SLOT_MAX}; an account not listed uses
    # Dispatcharr's max_streams (0 there = no limit known). dev105: empty by default (no install-specific ids
    # ship); set it with PUT /api/settings {"dvrSlots": {...}}.
    "dvrSlots": {},
    # dev104 DVR disk guard (dvr.py): new recordings / series rules / extends are refused below dvrMinFreeGb
    # (GB free on the measured disk) unless the user confirms; below dvrWarnFreeGb the UI marks the disk low.
    # Zapp never stops a running recording and never deletes anything on its own (manual delete only).
    "dvrMinFreeGb": 20,
    "dvrWarnFreeGb": 50,
    # 1.1: "all" (every Dispatcharr channel, the old behaviour) or one Dispatcharr channel profile id: Live, guide,
    # favourites and reminders show only its channels (channels.py; recordings stay). Admin-only like every PUT.
    "channelProfile": "all",
    # 1.1-dev5 TV app from GitHub Releases (tvfetch.py): "off" | "fetch" (daily, store a newer APK) | "update" (fetch
    # + ask every older TV to update). tvAppRepo = the public TV repo (owner/name on github.com). Admin-only like every PUT.
    "tvAppAuto": "off",
    "tvAppRepo": "Brxdy22/Zapp-AndroidTV",
    # 1.1-dev7: "on" = a TV that downloaded + verified a new app waits for Approve install in Settings > Devices (or
    # its own Install now button); "off" = it installs at once (TV 1.1 and older never wait). Admin-only like every PUT.
    "tvAppApprove": "on",
    # 1.1-dev9: hours an ADB helper job may wait for its TV (reachable + idle) before it fails. Admin-only like every PUT.
    "helperDeadlineHours": 24,
    # 1.1-dev11 scheduled TV app update (tvsched.py): {mode off|daily|weekly, time "HH:MM" server local time, days
    # [0-6] (weekly, 0 = Monday), via auto|app|helper, approve bool}. Admin-only like every PUT.
    "tvAppSchedule": {"mode": "off", "time": "03:00", "days": [], "via": "auto", "approve": True},
    # 1.1-dev12: ADB helper keeps checking TV connections (connect-only probe, helper.py config()): {enabled bool,
    # intervalMin 5|10|15|30|60, quiet null | {from, to} "HH:MM" server local time (may wrap midnight)}. Admin-only PUT.
    "helperKeepalive": {"enabled": False, "intervalMin": 15, "quiet": None},
}
DISK_MAX = 2000  # GB, top of the dvrMinFreeGb / dvrWarnFreeGb clamp (bottom 1)
SLOT_MAX = 16  # most real slots one account may be given in dvrSlots
OFF_MAX = 720  # same as guide.OFF_MAX and frontend/src/epgoff.js MAX
OFF_KEYS = 64  # EPG sources kept in epgOffsets
_SRC_ID = re.compile(r"[0-9]{1,12}")


def ok_offsets(v) -> bool:
    """{source id (digits): int minutes}; any int is accepted here and clamped by fix_offsets."""
    return (isinstance(v, dict) and len(v) <= OFF_KEYS
            and all(isinstance(k, str) and _SRC_ID.fullmatch(k) and type(x) is int for k, x in v.items()))


def fix_offsets(v) -> dict:
    """Clamp to -OFF_MAX..OFF_MAX, drop zeros (0 = no change, the default)."""
    out = {}
    for k, x in v.items():
        x = max(-OFF_MAX, min(OFF_MAX, x))
        if x:
            out[k] = x
    return out


def _gb_int(v) -> bool:
    return type(v) is int


def fix_gb(v) -> int:
    return max(1, min(DISK_MAX, v))


def disk_limits(s: dict) -> tuple[int, int]:
    """(min GB, warn GB) from a settings dict; warn is never below min."""
    mn = s.get("dvrMinFreeGb", DEFAULTS["dvrMinFreeGb"])
    wn = s.get("dvrWarnFreeGb", DEFAULTS["dvrWarnFreeGb"])
    mn = fix_gb(mn) if _gb_int(mn) else DEFAULTS["dvrMinFreeGb"]
    wn = fix_gb(wn) if _gb_int(wn) else DEFAULTS["dvrWarnFreeGb"]
    return mn, max(mn, wn)


def ok_slots(v) -> bool:
    """{account id (digits): int}; clamped by fix_slots."""
    return (isinstance(v, dict) and len(v) <= OFF_KEYS
            and all(isinstance(k, str) and _SRC_ID.fullmatch(k) and type(x) is int for k, x in v.items()))


def fix_slots(v) -> dict:
    """Clamp to 0..SLOT_MAX, drop zeros (0 = not set: Dispatcharr's max_streams counts)."""
    out = {}
    for k, x in v.items():
        x = max(0, min(SLOT_MAX, x))
        if x:
            out[k] = x
    return out


def _sched_ok(v) -> bool:
    from .tvsched import ok  # 1.1-dev11
    return ok(v)


def _sched_fix(v) -> dict:
    from .tvsched import fix
    return fix(v)


KA_INTERVALS = (5, 10, 15, 30, 60)
_HHMM = re.compile(r"([01]\d|2[0-3]):[0-5]\d\Z")


def ka_ok(v) -> bool:
    """1.1-dev12 helperKeepalive: known keys only, each valid (missing = default); quiet from != to."""
    if not isinstance(v, dict) or not set(v) <= {"enabled", "intervalMin", "quiet"}:
        return False
    if "enabled" in v and type(v["enabled"]) is not bool:
        return False
    if "intervalMin" in v and not (type(v["intervalMin"]) is int and v["intervalMin"] in KA_INTERVALS):
        return False
    q = v.get("quiet")
    if q is not None:
        if not isinstance(q, dict) or set(q) != {"from", "to"}:
            return False
        if not all(type(q[k]) is str and _HHMM.fullmatch(q[k]) for k in ("from", "to")) or q["from"] == q["to"]:
            return False
    return True


def ka_fix(v) -> dict:
    d = DEFAULTS["helperKeepalive"]
    q = v.get("quiet")
    return {"enabled": v.get("enabled", d["enabled"]), "intervalMin": v.get("intervalMin", d["intervalMin"]),
            "quiet": {"from": q["from"], "to": q["to"]} if q else None}


def _repo_ok(v) -> bool:
    from .tvfetch import ok_repo  # 1.1-dev5
    return ok_repo(v)


_LANG = re.compile(r"[a-z]{2,3}")
_OK = {
    "maxTiles": lambda v: type(v) is int and v in (1, 2, 4),
    "liveLatency": lambda v: v in LATENCY,
    "skipStep": lambda v: type(v) is int and v in (10, 15, 20, 30),
    "autoNext": lambda v: type(v) is bool,
    "guideWide": lambda v: type(v) is bool,
    "providerOrder": lambda v: ok_order(v),
    "accent": lambda v: type(v) is str and v in ACCENTS,
    "theme": lambda v: v in ("dark", "light"),
    "audioLang": lambda v: v == "" or (type(v) is str and bool(_LANG.fullmatch(v))),
    "subLang": lambda v: v in ("", "on") or (type(v) is str and bool(_LANG.fullmatch(v))),
    "subSize": lambda v: v in ("s", "m", "l", "xl"),
    "subBg": lambda v: type(v) is bool,
    "trailers": lambda v: type(v) is bool,
    "trailersTv": lambda v: type(v) is bool,
    "epgOffsets": ok_offsets,
    "dvrGuard": lambda v: type(v) is bool,
    "dvrSlots": ok_slots,
    "dvrMinFreeGb": _gb_int,
    "dvrWarnFreeGb": _gb_int,
    "channelProfile": lambda v: v == "all" or (type(v) is int and 0 < v < 10 ** 12),
    "tvAppAuto": lambda v: v in ("off", "fetch", "update"),
    "tvAppRepo": lambda v: _repo_ok(v),
    "tvAppApprove": lambda v: v in ("on", "off"),
    "helperDeadlineHours": lambda v: type(v) is int and 1 <= v <= 72,
    "tvAppSchedule": _sched_ok,
    "helperKeepalive": ka_ok,
}
_FIX = {"epgOffsets": fix_offsets, "dvrSlots": fix_slots, "dvrMinFreeGb": fix_gb, "dvrWarnFreeGb": fix_gb,
        "tvAppSchedule": _sched_fix, "helperKeepalive": ka_fix}  # applied after the check (clean, stored)
MAX_BODY = 4096


def clean(raw) -> dict | None:
    """Valid known keys of a PUT body; None if the body is not an object or any known key is bad."""
    if not isinstance(raw, dict):
        return None
    out = {}
    for k, v in raw.items():
        if k not in _OK:
            continue  # newer/older frontend: ignore
        if not _OK[k](v):
            return None
        out[k] = _FIX[k](v) if k in _FIX else v
    if "dvrMinFreeGb" in out and "dvrWarnFreeGb" in out:  # both in one PUT: warn never below min
        out["dvrWarnFreeGb"] = max(out["dvrMinFreeGb"], out["dvrWarnFreeGb"])
    return out


class Settings:
    def __init__(self, conn):
        self.conn = conn
        conn.execute(SCHEMA)
        conn.commit()

    def stored(self) -> dict:
        out = {}
        for k, raw in self.conn.execute("SELECT key, value FROM settings"):
            try:
                v = json.loads(raw)
            except ValueError:
                continue
            if k in _OK and _OK[k](v):
                out[k] = _FIX[k](v) if k in _FIX else v
        return out

    def value(self, key):
        """One setting (default when unset or invalid): a single-row read for hot-ish paths (1.1-dev7 /me)."""
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        try:
            v = json.loads(row[0]) if row else None
        except ValueError:
            v = None
        if row and key in _OK and _OK[key](v):
            return _FIX[key](v) if key in _FIX else v
        d = DEFAULTS.get(key)
        return {**d} if isinstance(d, dict) else d

    def get(self) -> dict:
        """{"settings": all keys with defaults filled, "saved": keys stored on the server}."""
        s = self.stored()
        out = {**DEFAULTS, **s}
        if "tvAppSchedule" not in s:
            out["tvAppSchedule"] = {**DEFAULTS["tvAppSchedule"], "days": []}  # a copy: callers may change it
        if "helperKeepalive" not in s:
            out["helperKeepalive"] = {**DEFAULTS["helperKeepalive"]}
        return {"settings": out, "saved": sorted(s)}

    def put(self, patch: dict) -> dict:
        self.conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                              [(k, json.dumps(v)) for k, v in patch.items()])
        self.conn.commit()
        return self.get()


# ---------- dashboard layouts (meta table, one per tab) ----------
LAYOUT_KEY = "dashboard.layout"  # Server tab (the original key, unchanged)
LAYOUT_KEYS = {"server": LAYOUT_KEY, "catalog": "dashboard.layout.catalog"}
LAYOUT_MAX = 8192  # bytes per tab; a layout is a few hundred


def clean_layout(raw):
    """Clean a dashboard layout: {"order": [box ids], "sizes": {id: {"w": px, "h": px}}, "locked": bool}.
    Unknown keys (e.g. the old Catalog "seen" list) are dropped.
    None if malformed. Missing/non-bool locked -> False."""
    if not isinstance(raw, dict) or not isinstance(raw.get("order"), list):
        return None
    ok = lambda x: isinstance(x, str) and 0 < len(x) <= 40  # noqa: E731
    order = []
    for x in raw["order"][:100]:
        if ok(x) and x not in order:
            order.append(x)
    sizes = {}
    rs = raw.get("sizes")
    if isinstance(rs, dict):
        for k, v in list(rs.items())[:100]:
            if ok(k) and isinstance(v, dict):
                w, h = v.get("w"), v.get("h")
                w = int(w) if isinstance(w, (int, float)) and 0 < w < 10000 else 0
                h = int(h) if isinstance(h, (int, float)) and 0 < h < 10000 else 0
                if w or h:
                    sizes[k] = {"w": w, "h": h}
    return {"order": order, "sizes": sizes, "locked": raw.get("locked") is True}


def layout_key(tab):
    """meta key of a dashboard tab's layout (server|catalog|svc:<Service>), None for an unknown tab."""
    key = LAYOUT_KEYS.get(tab)
    if key is None and tab.startswith("svc:") and 4 < len(tab) <= 64:  # one layout per streaming-service sub tab
        key = "dashboard.layout." + tab
    return key


# ---------- Data/Server actions (Settings tab) ----------
async def reindex(state, pid=1) -> dict:
    """Rebuild the movie + series index now and refresh channels + guide on their next request: the Dispatcharr
    sync's own entry (dwatch.sync, force), so rebuild = sync."""
    w = getattr(state, "dwatch", None)
    if w is not None:
        return await w.sync(force=True)
    started = [c.reindex() for c in (state.catalog, state.series)]
    state.channels.fetched = 0
    state.guide.fetched = 0
    return {"started": any(started)}


async def refill(state, pid=1) -> dict:
    """TMDB fill now, failed titles included (normally retried after a day)."""
    started = [c.refill() for c in (state.catalog, state.series)]
    return {"started": any(started), "on": state.tmdb.on}


async def clear_posters(state, pid=1) -> dict:
    """Drop the poster + episode still caches (memory and disk); they refetch on demand."""
    n = 0
    for lg in (state.posters, state.stills):
        n += await asyncio.to_thread(lg.clear)
    log.info("poster cache cleared: %d files", n)
    return {"files": n}


def _clear_rows(state, table, pid) -> int:
    st = state.stats
    with st.dblock:
        n = st.conn.execute(f"DELETE FROM {table} WHERE profile_id = ?", (pid,)).rowcount
        st.conn.commit()
    return n


async def clear_continue(state, pid=1) -> dict:
    """Zapp's own resume points (Continue watching) of the active profile. AerioTV progress is synced
    read-only and stays."""
    n = await asyncio.to_thread(_clear_rows, state, "resume", pid)
    state.playback._changed()
    state.shelves.seeds.pop(pid, None)
    return {"rows": n}


async def clear_history(state, pid=1) -> dict:
    """The active profile's play log (Dashboard usage numbers, 'because you watched' seeds)."""
    n = await asyncio.to_thread(_clear_rows, state, "plays", pid)
    from .stats import drop  # lazy import

    drop(state.stats.pieces, "use")
    drop(state.stats.pieces, "pb")
    state.playback._changed()
    state.shelves.seeds.pop(pid, None)
    return {"rows": n}


ACTIONS = {
    "reindex": reindex,
    "tmdb-refill": refill,
    "clear-posters": clear_posters,
    "clear-continue": clear_continue,
    "clear-history": clear_history,
}
