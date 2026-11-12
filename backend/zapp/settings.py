"""User settings (Settings tab): one `settings` table, key -> JSON value, shared by every browser.
Unknown keys and bad values are dropped; missing keys fall back to DEFAULTS.
Also the Data/Server actions (reindex, TMDB refill, cache and history clears)."""
import asyncio
import json
import logging

log = logging.getLogger("zapp.settings")

SCHEMA = "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)"

LATENCY = ("low", "normal", "safe")  # live delay presets, mapped to hls.js numbers by the frontend
DEFAULTS = {
    "maxTiles": 4,  # Live tiles cap: 1, 2 or 4 (layouts are 1, 2, 4)
    "liveLatency": "normal",
    "skipStep": 10,  # seconds, VOD + live DVR skip buttons
    "autoNext": True,  # play the next episode after a short countdown
    "guideWide": False,  # Live page: full-width player
}
_OK = {
    "maxTiles": lambda v: type(v) is int and v in (1, 2, 4),
    "liveLatency": lambda v: v in LATENCY,
    "skipStep": lambda v: type(v) is int and v in (10, 15, 20, 30),
    "autoNext": lambda v: type(v) is bool,
    "guideWide": lambda v: type(v) is bool,
}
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
        out[k] = v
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
                out[k] = v
        return out

    def get(self) -> dict:
        """{"settings": all keys with defaults filled, "saved": keys stored on the server}."""
        s = self.stored()
        return {"settings": {**DEFAULTS, **s}, "saved": sorted(s)}

    def put(self, patch: dict) -> dict:
        self.conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                              [(k, json.dumps(v)) for k, v in patch.items()])
        self.conn.commit()
        return self.get()


# ---------- Data/Server actions (Settings tab) ----------
async def reindex(state) -> dict:
    """Rebuild the movie + series index now and refresh channels + guide on their next request."""
    started = [c.reindex() for c in (state.catalog, state.series)]
    state.channels.fetched = 0  # stale: next request answers from cache and refreshes in the background
    state.guide.fetched = 0
    return {"started": any(started)}


async def refill(state) -> dict:
    """TMDB fill now, failed titles included (normally retried after a day)."""
    started = [c.refill() for c in (state.catalog, state.series)]
    return {"started": any(started), "on": state.tmdb.on}


async def clear_posters(state) -> dict:
    """Drop the poster + episode still caches (memory and disk); they refetch on demand."""
    n = 0
    for lg in (state.posters, state.stills):
        n += await asyncio.to_thread(lg.clear)
    log.info("poster cache cleared: %d files", n)
    return {"files": n}


def _clear_rows(state, table) -> int:
    st = state.stats
    with st.dblock:
        n = st.conn.execute(f"DELETE FROM {table}").rowcount
        st.conn.commit()
    return n


async def clear_continue(state) -> dict:
    """Zapp's own resume points (Continue watching). AerioTV progress is synced read-only and stays."""
    n = await asyncio.to_thread(_clear_rows, state, "resume")
    state.playback._changed()
    state.shelves.seeds = (0.0, [], frozenset())
    return {"rows": n}


async def clear_history(state) -> dict:
    """The play log (Server tab usage numbers, 'because you watched' seeds)."""
    n = await asyncio.to_thread(_clear_rows, state, "plays")
    state.stats.pieces.pop("db", None)
    state.stats.pieces.pop("pb", None)
    state.playback._changed()
    state.shelves.seeds = (0.0, [], frozenset())
    return {"rows": n}


ACTIONS = {
    "reindex": reindex,
    "tmdb-refill": refill,
    "clear-posters": clear_posters,
    "clear-continue": clear_continue,
    "clear-history": clear_history,
}
