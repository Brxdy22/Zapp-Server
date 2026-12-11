"""404 backstop (0.6-dev76): a title page, info or play call hits a Dispatcharr 404 for a movie, series or episode id
(an old link, a stale row, a tab open across a VOD refresh). First vod_remap (the index build's remap, remap.py):
a new id answers at once (the details routes serve the new title's body, its "id" tells the page to follow;
info / play answer 404 {"moved": new id}). No new id known: the VOD probe of dwatch is armed so the next build can
find it, at most once per ARM_EVERY (a crawler or a broken list never turns into a probe storm).

Only 404 paths run this: a normal 200 costs nothing extra. Episodes: vod_remap (episode relink), else the season +
episode the id was played under (ep_keys, AerioTV progress) in the episode list of the series (moved by vod_remap
when the series was made again): one episode list read (cached by shows.py), only on the 404 path.
"""
import logging
import sqlite3
import time

from . import remap

log = logging.getLogger("zapp.backstop")

ARM_EVERY = 600.0  # s between two VOD probe arms from 404s


class Gone(RuntimeError):
    """Dispatcharr has no such title (404). A RuntimeError: older handlers keep treating it as a failed call."""


def is404(e) -> bool:
    if isinstance(e, Gone):
        return True
    r = getattr(e, "response", None)
    return getattr(r, "status_code", None) == 404


class Backstop:
    def __init__(self, db, dwatch=None, shows=None, clock=time.monotonic):
        self.db = db
        self.dwatch = dwatch
        self.shows = shows
        self.clock = clock
        self.armed_at = None
        self.arms = 0
        self.hits = 0

    def arm(self, kind, i) -> bool:
        """Arm the VOD probe for a 404 with no known new id: once per ARM_EVERY. True when armed now."""
        now = self.clock()
        if self.dwatch is None or (self.armed_at is not None and now - self.armed_at < ARM_EVERY):
            return False
        self.armed_at = now
        self.arms += 1
        log.info("%s %s: Dispatcharr 404, no new id known: VOD probe armed", kind, i)
        self.dwatch.arm()
        return True

    def lookup(self, kind, i):
        try:
            return remap.resolve(self.db, kind, i)
        except sqlite3.Error as e:
            log.warning("remap lookup %s %s: %s", kind, i, e)
            return None

    def find(self, kind, i):
        """Movie / series: new id from vod_remap, else None (and the probe armed)."""
        n = self.lookup(kind, i)
        if n is not None and n != i:
            self.hits += 1
            log.info("%s %s moved to %s (vod_remap)", kind, i, n)
            return n
        self.arm(kind, i)
        return None

    def _played_as(self, eid):
        """(sid, season, episode) an old episode id was played / tracked under, or None."""
        for sql in ("SELECT sid, season, ep FROM ep_keys WHERE id = ?",
                    "SELECT sid, season, ep FROM aerio_progress WHERE kind = 'episode' AND item = ?"):
            try:
                r = self.db.execute(sql, (eid,)).fetchone()
            except sqlite3.Error:
                continue
            if r and r[0] is not None and r[1] is not None and r[2] is not None:
                return r
        return None

    async def episode(self, eid):
        """New id of a gone episode: vod_remap, else its season + episode in its (moved) series' list."""
        n = self.lookup("episode", eid)
        if n is not None and n != eid:
            self.hits += 1
            return n
        k = self._played_as(eid)
        if k and self.shows is not None:
            sid = self.lookup("series", k[0]) or k[0]
            try:
                info = await self.shows._info(sid, stale=False)  # dev135: a fresh list (moved episode ids)
            except Exception as e:
                log.info("episode %s: no episode list of series %s: %s", eid, sid, type(e).__name__)
                info = None
            for e in (info or {}).get("eps") or ():
                if e["s"] == k[1] and e["n"] == k[2] and e["id"] != eid:
                    self.hits += 1
                    log.info("episode %s moved to %s (series %s S%s E%s)", eid, e["id"], sid, k[1], k[2])
                    return e["id"]
        self.arm("episode", eid)
        return None
