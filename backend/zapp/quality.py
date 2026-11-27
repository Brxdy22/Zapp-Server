"""Probe-derived quality badges (0.6-dev49): 4K / HDR10 / HLG / DV / 5.1 / 7.1 per title.

Flags come ONLY from probes the player already runs (vod.Vod.info: a new probe, or a cached one when the
title plays again). Zapp never probes to get a badge: each probe opens a provider stream (a slot).
Positive only: no flag = unknown, never "SDR" / "stereo". 10-bit alone is not HDR (yuv420p10le SDR is
common); HDR10 = color_transfer smpte2084, HLG = arib-std-b67, DV = a DOVI configuration record in the
stream side data.

Store: vod_quality (kind, id, flags, probed) (v6 table, db.V6_TABLES; no new migration). kind movie / episode /
series (a series takes the flags of its episode played last: badges are per source, the last one played).
All rows are kept in memory (small: one per played title); cards read it with a dict lookup, no query.

Cards: tile chips `qs` (max 2: 4K + DV or HDR), only when the probe adds something to the name flag `q`
(old clients / the APK keep reading `q`). Title page: `qa` (4K, DV / HDR10 / HLG, 5.1 / 7.1, SUB).
dev93: flag SUB = the probe saw at least one text subtitle track (the ones the player can show); cards carry it
as `sb: 1` (the "Subs" tile badge), apart from the 2 quality chips. Positive only, like the rest: a title never
played has no probe, so no badge.
"""
import json
import logging
import time

log = logging.getLogger("zapp.quality")

TILE_MAX = 2
ORDER = ("4K", "DV", "HDR10", "HLG", "7.1", "5.1", "SUB")


def is_dovi(stream: dict) -> bool:
    """Dolby Vision: a DOVI configuration record in the stream's side data (ffprobe side_data_list)."""
    for sd in (stream or {}).get("side_data_list") or ():
        t = str(sd.get("side_data_type") or "").lower()
        if "dovi" in t or "dolby vision" in t:
            return True
    return False


def video_extra(stream: dict) -> dict:
    """Probe fields of the video stream the badges need (kept in the cached probe info)."""
    s = stream or {}
    out = {"transfer": s.get("color_transfer") or None, "primaries": s.get("color_primaries") or None}
    if is_dovi(s):
        out["dovi"] = True
    return out


def flags(info: dict) -> list:
    """Probe info (vod._probe, new or old cached rows) -> flags in ORDER. Old rows (no transfer) give 4K
    and the audio flags only."""
    if not isinstance(info, dict):
        return []
    v = info.get("video") or {}
    out = set()
    try:
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    except (TypeError, ValueError):
        w = h = 0
    if h >= 1600 or w >= 3200:
        out.add("4K")
    tr = str(v.get("transfer") or "").lower()
    if tr == "smpte2084":
        out.add("HDR10")
    elif tr == "arib-std-b67":
        out.add("HLG")
    if v.get("dovi"):
        out.add("DV")
    aud = ((info.get("tracks") or {}).get("audio") or [])
    a = next((t for t in aud if t.get("default")), None) or (aud[0] if aud else None) or info.get("audio") or {}
    try:
        ch = int(a.get("channels") or 0)
    except (TypeError, ValueError):
        ch = 0
    if ch >= 8:
        out.add("7.1")
    elif ch >= 6:
        out.add("5.1")
    if any(isinstance(t, dict) and t.get("text") for t in ((info.get("tracks") or {}).get("subs") or ())):
        out.add("SUB")
    return [f for f in ORDER if f in out]


def tile(fl, q=None) -> list:
    """Tile chips: 4K (name or probe) + one dynamic range chip (DV, else HDR for HDR10 / HLG). Max 2."""
    fl = fl or ()
    out = ["4K"] if (q == "4K" or "4K" in fl) else []
    if "DV" in fl:
        out.append("DV")
    elif "HDR10" in fl or "HLG" in fl:
        out.append("HDR")
    return out[:TILE_MAX]


def page(fl, q=None) -> list:
    """Title page chips: 4K, one dynamic range word (DV over HDR10 over HLG), one audio word."""
    fl = fl or ()
    out = ["4K"] if (q == "4K" or "4K" in fl) else []
    out += [next(f for f in ("DV", "HDR10", "HLG") if f in fl)] if any(f in fl for f in ("DV", "HDR10", "HLG")) else []
    out += [next(f for f in ("7.1", "5.1") if f in fl)] if any(f in fl for f in ("7.1", "5.1")) else []
    if "SUB" in fl:
        out.append("SUB")
    return out


class Quality:
    def __init__(self, db):
        self.db = db
        self.map: dict = {}  # (kind, id) -> tuple of flags
        self.on_change = []  # callbacks (kind, id): cached list / title bodies holding the old flags
        try:
            self.map = {(k, i): tuple(f.split("|")) for k, i, f in
                        db.execute("SELECT kind, id, flags FROM vod_quality WHERE flags != ''")}
        except Exception as e:  # table missing (pre-v6 test DBs)
            log.debug("vod_quality: %s", type(e).__name__)

    def load(self):
        """Read every row again (after the index build's id remap moved rows to new ids)."""
        try:
            self.map = {(k, i): tuple(f.split("|")) for k, i, f in
                        self.db.execute("SELECT kind, id, flags FROM vod_quality WHERE flags != ''")}
        except Exception as e:
            log.debug("vod_quality: %s", type(e).__name__)

    def get(self, kind, i) -> tuple:
        return self.map.get((kind, i), ())

    def apply(self, card: dict, kind: str, i) -> dict:
        """Tile chips on an outgoing card, only when the probe adds to the name flag (lean payload)."""
        fl = self.map.get((kind, i))
        if fl:
            qs = tile(fl, card.get("q"))
            if qs and qs != ([card["q"]] if card.get("q") else []):
                card["qs"] = qs
            if "SUB" in fl:
                card["sb"] = 1
        return card

    def put(self, kind: str, i: int, fl, probed=None, notify=True) -> bool:
        """Store one title's flags (positive only: an empty result keeps nothing). True when changed."""
        t = tuple(fl or ())
        if self.map.get((kind, i), ()) == t:
            return False
        if t:
            self.db.execute("INSERT OR REPLACE INTO vod_quality (kind, id, flags, probed) VALUES (?, ?, ?, ?)",
                            (kind, i, "|".join(t), probed or time.time()))
            self.map[(kind, i)] = t
        else:
            self.db.execute("DELETE FROM vod_quality WHERE kind = ? AND id = ?", (kind, i))
            self.map.pop((kind, i), None)
        if notify:
            for f in self.on_change:
                try:
                    f(kind, i)
                except Exception as e:
                    log.debug("on_change: %s", type(e).__name__)
        return True

    def note(self, info: dict, sid=None) -> bool:
        """After a play's probe (new or cached): the title's flags, an episode's also onto its series."""
        if not isinstance(info, dict):
            return False
        mid = info.get("id")
        fl = flags(info)
        ch = False
        try:
            if isinstance(mid, str) and mid.startswith("e"):
                ch = self.put("episode", int(mid[1:]), fl, info.get("probed"))
                sid = sid or info.get("sid")
                if sid:
                    ch = self.put("series", int(sid), fl, info.get("probed")) or ch
            elif mid is not None:
                ch = self.put("movie", int(mid), fl, info.get("probed"))
        except (TypeError, ValueError):
            return False
        if ch:
            self.db.commit()
        return ch

    def backfill(self) -> int:
        """Old cached probes (vodinfo:<id>, before dev49: no color_transfer) -> 4K / 5.1 / 7.1 flags of titles
        with no row yet. No probe, no provider traffic. Episodes find their series in resume / plays."""
        n = 0
        rows = self.db.execute("SELECT key, value FROM cache WHERE key LIKE 'vodinfo:%' AND key NOT LIKE '%@%'").fetchall()
        sids = {}
        for q in ("SELECT item, sid FROM resume WHERE kind = 'episode' AND sid IS NOT NULL",
                  "SELECT CAST(substr(item, 2) AS INTEGER), sid FROM plays WHERE kind = 'episode' AND sid IS NOT NULL "
                  "AND item LIKE 'e%'",
                  "SELECT item, sid FROM aerio_progress WHERE kind = 'episode' AND sid IS NOT NULL"):
            try:
                sids.update(self.db.execute(q).fetchall())
            except Exception as e:  # optional table missing on a bare DB: skip that source of sids
                log.debug("quality sid query skipped: %r", e)
        for key, value in rows:
            try:
                info = json.loads(value)
            except (TypeError, ValueError):
                continue
            mid = key[len("vodinfo:"):]
            if mid.startswith("e"):
                try:
                    eid = int(mid[1:])
                except ValueError:
                    continue
                todo = [("episode", eid)] + ([("series", int(sids[eid]))] if sids.get(eid) else [])
            else:
                try:
                    todo = [("movie", int(mid))]
                except ValueError:
                    continue
            fl = flags(info)
            for kind, i in todo:
                if fl and (kind, i) not in self.map and self.put(kind, i, fl, info.get("probed"), notify=False):
                    n += 1
        if n:
            self.db.commit()
        return n
