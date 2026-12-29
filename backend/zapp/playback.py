"""Dashboard Catalog tab (playback page): GET /api/playback.

Same rules as stats.py: nothing here sits on the playback path. Work runs
only while someone polls. The play-log part (rows, charts, rankings, artwork
lookups) is one background pass on the stats SQLite connection, cached for
TTL["pb"] and dropped when a play is logged; "now playing" is read from the
in-memory job tables on every (3 s cached) answer. Artwork is resolved from
local tables only (catalog index, TMDB cache rows, channel list) and sent as
zapp image URLs, so the browser never talks to an outside host.

Billboard (hero carousel): "popular" = the Movies/Series Popular sort, top
POP_N each, from the local index (TTL["hero"]); TMDB backdrop/overview from
the cache rows; titles without a cache row are fetched once in the
background, a few per WARM_EVERY (TMDB only, never Dispatcharr).
"resume" = VOD positions the player reports (POST /api/vod/resume, every
~15 s while playing, on pause/close), one row per movie / episode;
in progress = RES_MIN..RES_MAX of the duration, episodes grouped per series
(latest episode wins), TTL["res"], dropped on each report. A series whose
latest episode is finished shows its next one ("next up": the first
unfinished episode after it in play order, specials left out) from the
episode list Shows keeps in memory; a list not there yet is loaded once in
the background (NEXT_RETRY) and the row is rebuilt.
AerioTV watch progress (sync.py pull, read-only) sits in its own table
(aerio_progress, replaced whole on each changed pull); per movie / episode the
newer of the two rows wins, so a title watched on a TV shows here too. Its
"finished" flag and Zapp's own near-end positions make the played marks
(GET /api/vod/played).
"""
import asyncio
import json
import logging
import re
import sqlite3
import time

from .titles import disp
from . import db as dbm
from . import remap
from .profiles import DEFAULT, layout_prefix

log = logging.getLogger("zapp.playback")

BODY_TTL = 3.0
ART_MAX = 800
DAYS = 30  # per-day chart, top lists, heatmap, split
STREAK_DAYS = 400
RECENT_ROWS = 400
RECENT_TITLES = 20
RECENT_CHANNELS = 15
TOP = 10
SEG = 6  # vod.SEG: HLS segment length (s)
POP_N = 10  # popular titles per kind
RES_N = 12  # Continue watching cards per kind (movies, episodes): heavy movie use never squeezes series out
RES_MIN, RES_MAX = 0.03, 0.92  # in progress between these shares of the duration
RES_KEEP = 365 * 86400
EPS_WAIT = 0.3  # s a Continue watching answer waits for next-up episode lists (the rest load in the background)
NEXT_RETRY = 600  # s before a series whose episode list could not be loaded is tried again (next up)
HIDE_MAX = 500  # hidden Continue watching titles kept per profile
WARM_EVERY = 600  # s between background TMDB fetches for popular titles without art
OVERVIEW = 280
RESUME_SCHEMA = """
CREATE TABLE IF NOT EXISTS resume (
  profile_id INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL, item INTEGER NOT NULL, sid INTEGER, name TEXT, pos REAL,
  dur REAL, updated REAL, PRIMARY KEY (profile_id, kind, item)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS resume_updated ON resume (updated);
CREATE TABLE IF NOT EXISTS aerio_progress (
  kind TEXT, item INTEGER, sid INTEGER, season INTEGER, ep INTEGER, pos REAL, dur REAL, updated REAL,
  done INTEGER, PRIMARY KEY (kind, item)) WITHOUT ROWID;
"""


def merged(local, aerio):
    """Newest row per (kind, item) from Zapp's resume rows (kind, item, sid, name,
    pos, dur, updated) and AerioTV rows (kind, item, sid, season, ep, pos, dur,
    updated, done). Out: (kind, item, sid, name, pos, dur, updated, done, season,
    ep), newest first. An AerioTV row with no position and not finished (its
    "next episode" placeholder) carries nothing and is left out."""
    best = {}
    for kind, item, sid, name, pos, dur, upd in local:
        done = 1 if dur and pos / dur >= RES_MAX else 0
        best[(kind, item)] = (kind, item, sid, name, pos, dur, upd, done, None, None)
    for kind, item, sid, season, ep, pos, dur, upd, done in aerio:
        if not done and (not pos or not dur):
            continue
        k = (kind, item)
        old = best.get(k)
        if old is None or upd > old[6]:
            best[k] = (kind, item, sid or (old and old[2]), old and old[3], pos, dur, upd, done, season, ep)
    return sorted(best.values(), key=lambda r: -r[6])


def next_up(order, finished, last):
    """Next-up episode of a series: the first episode after `last` (the latest finished one) in play order
    that is not finished, or None (last not in the list, or nothing after it left to watch)."""
    try:
        i = order.index(last)
    except ValueError:
        return None
    return next((e for e in order[i + 1:] if e not in finished), None)


_SE = re.compile(r"S(\d+)E(\d+)")


def play_key(r, eps):
    """(season, episode) of a merged() episode row for the play-order tie break: the episode list (eps: id ->
    {"s", "n"}), else the AerioTV row's season / ep, else "S1E7" in the name label; specials (season 0) and
    unknown rank lowest. Movies: (0, 0)."""
    if r[0] != "episode":
        return (0, 0)
    e = eps.get(r[1]) if eps else None
    s, n = (e["s"], e["n"]) if e else (r[8], r[9])
    if s is None and n is None:
        m = _SE.search(r[3] or "")
        s, n = (int(m[1]), int(m[2])) if m else (None, None)
    return (s if s else -1, n or 0)


def by_activity(rows, eps):
    """merged() rows newest first; rows with the same time (a batch "mark watched") by play order, the highest
    episode first, so the latest finished one (next up) is right."""
    return sorted(rows, key=lambda r: (-r[6], tuple(-x for x in play_key(r, eps))))


def in_progress(r):
    """A merged() row is in progress: not finished, between RES_MIN and RES_MAX."""
    return bool(not r[7] and r[5] and RES_MIN <= r[4] / r[5] < RES_MAX)


PATH_RE = re.compile(r"^/?[A-Za-z0-9_-]{4,64}\.(jpg|jpeg|png)$")


def _img(kind, p):
    return f"/api/vod/image/{kind}/{p.lstrip('/')}" if isinstance(p, str) and PATH_RE.match(p) else None


RECENT_DAYS = 14  # "Just added" tag window
BULK_DAYS = 2  # titles added within this of the oldest add date count as the first import, never "recent"


def recent_cutoff(oldest, now=None):
    """Added time after which a title counts as recently added (None: no add dates)."""
    if oldest is None:
        return None
    return max((now or time.time()) - RECENT_DAYS * 86400, oldest + BULK_DAYS * 86400)


def is_new(added, cutoff) -> bool:
    """dev93 "New" tile badge: added within RECENT_DAYS (14) and not part of the first import (BULK_DAYS after
    the oldest add date). The same rule as the "Just added" tag; index data only, no request."""
    return bool(added) and cutoff is not None and added >= cutoff


def card_tag(kind, year, ryear, added, cutoff, cur=None):
    """Tile badge from index data only: series still airing this year after an earlier start ->
    "New episodes", added lately (not the first import) -> "Just added", released this year
    -> "New release". Distinct words so the two "new" meanings never read alike. None when
    nothing supports one."""
    cur = cur or time.localtime().tm_year
    if kind == "series" and ryear == cur and year and year < cur:
        return "New episodes"
    if added and cutoff is not None and added >= cutoff:
        return "Just added"
    if year == cur:
        return "New release"
    return None


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _sname(name):
    """Series name of an episode play name ("Series · S1E2 · Title")."""
    return (name or "").split(" · ", 1)[0]


def _clip(t, n=OVERVIEW):
    t = " ".join(t.split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


def tmdb_text(ok, bd, tp, ov, g):
    """(backdrop, poster, overview, genres list) from json_valid + json_extract columns of a TMDB cache row."""
    if not ok:
        return None, None, "", []
    try:
        g = [x for x in json.loads(g or "[]") if isinstance(x, str)]
    except ValueError:
        g = []
    return bd, tp, _clip(ov or ""), g


def slide(kind, row, art, cut, cur=None):
    """Billboard slide (Spotlight popular + service boxes): row = catalog _ccols() order (id, name, year,
    rating, poster, tmdb_id, genres, added, ryear), art = tmdb_text() of its cache row (or empty)."""
    i, name, year, rating, poster, _tid, genres, added, ryear = row
    bd, tp, ov, tg = art
    return disp({"kind": kind, "id": i, "name": name, "year": year,
            "rating": round(rating, 1) if rating else None,
            "genres": (tg or [x for x in (genres or "").split("|") if x])[:3],
            "overview": ov,
            "poster": f"/api/vod/poster/{poster}" if poster else _img("poster", tp),
            "backdrop": _img("backdrop", bd),
            "tag": card_tag(kind, year, ryear, added, cut, cur)})


def _ep_label(name):
    parts = (name or "").split(" · ", 1)
    return parts[1] if len(parts) > 1 else ""


TITLE_KINDS = "kind IN ('movie', 'episode')"  # dev99: resume rows that are titles (not recordings)
TINY_POS = 10  # s: reports below this keep an existing resume spot (zero / early report guard)

class Playback:
    def __init__(self, stats):
        self.st = stats
        self.s = stats.s
        self.art: dict[tuple, dict] = {}  # (kind, id) -> artwork/meta, from local tables
        self.art_task = None
        self.body: dict = {}  # (scope, profile) -> (at, (without, with popular))
        self.gen = 0  # 1.1.2: bumped on every change (_changed): a Continue watching build that saw a change land
        # meanwhile (a hide, a report) is redone, so stats._kick never stores the list from before it
        self.backfilled = False
        self.chans: tuple[float, dict] = (-1.0, {})
        self.warm_task = None
        self.warm_at = 0.0
        self.played_body: dict = {}  # profile id -> GET /api/vod/played answer, all dropped on any progress change
        self.marks_memo: dict = {}  # profile id -> watch_marks() answer, dropped with played_body
        self.hist_memo: dict = {}  # profile id -> history.History._keys() answer, dropped with played_body
        self.need: set = set()  # series ids next up wanted an episode list for (_res -> _load_eps)
        self.tried: dict = {}  # series id -> last episode list load try
        self.eps_task = None
        with stats.dblock:
            stats.conn.executescript(RESUME_SCHEMA)
            dbm.v2_indexes(stats.conn)
            stats.conn.commit()

    # ---------- local lookups (worker thread, stats.dblock held) ----------
    def _q(self, sql, *a):
        try:
            return self.st.conn.execute(sql, a).fetchall()
        except sqlite3.OperationalError:
            return []  # catalog tables not built yet

    def _tmdb_art(self, key):
        r = self._q("SELECT json_extract(value, '$.backdrop'), json_extract(value, '$.poster') FROM cache "
                    "WHERE key = ? AND json_valid(value)", key)
        return r[0] if r else (None, None)

    def _tmdb_text(self, key):
        """(row exists, backdrop, poster, overview, genres list) from a TMDB cache row."""
        r = self._q("SELECT json_valid(value), json_extract(value, '$.backdrop'), json_extract(value, '$.poster'), "
                    "json_extract(value, '$.overview'), json_extract(value, '$.genres') FROM cache WHERE key = ?", key)
        if not r:
            return False, None, None, "", []
        return (True, *tmdb_text(*r[0]))

    def _dur(self, key):
        r = self._q("SELECT json_extract(value, '$.duration') FROM cache WHERE key = ? AND json_valid(value)",
                    f"vodinfo:{key}")
        return r[0][0] if r and r[0][0] else None

    def _resolve(self, key):
        kind, i = key
        out = {}
        if kind == "movie":
            r = self._q("SELECT name, year, poster, tmdb_id, dur FROM movies WHERE id = ?", i)
            if r:
                name, year, poster, tid, dur = r[0]
                out.update(name=name, year=year, dur=dur)
                bd, tp = self._tmdb_art(f"tmdb:movie:{tid}") if tid else (None, None)
                out["poster"] = f"/api/vod/poster/{poster}" if poster else _img("poster", tp)
                out["backdrop"] = _img("backdrop", bd)
            out["dur"] = self._dur(i) or out.get("dur")
        elif kind == "series":
            r = self._q("SELECT name, year, poster, tmdb_id FROM series WHERE id = ?", i)
            bd = tp = None
            if r:
                name, year, poster, tid = r[0]
                out.update(name=name, year=year)
                bd, tp = self._tmdb_art(f"tmdb:tv:{tid}") if tid else (None, None)
                out["poster"] = f"/api/vod/poster/{poster}" if poster else None
            info = (getattr(self.s, "shows", None) and self.s.shows.infos.get(i)) or None
            if info and isinstance(info[1], dict):  # series page opened before: its art paths, no request
                bd = bd or info[1].get("backdrop")
                tp = tp or info[1].get("cover")
            out["poster"] = out.get("poster") or _img("poster", tp)
            out["backdrop"] = _img("backdrop", bd)
        elif kind == "episode":
            out["dur"] = self._dur(f"e{i}")
        return out

    def _backfill(self):
        """Old episode rows (before the sid column): series id from the series name, once per start."""
        if self.backfilled:
            return
        self.backfilled = True
        try:
            self.st.conn.execute(
                "UPDATE plays SET sid = (SELECT s.id FROM series s WHERE s.name = "
                "CASE WHEN instr(plays.name, ' · ') > 0 THEN substr(plays.name, 1, instr(plays.name, ' · ') - 1) "
                "ELSE plays.name END ORDER BY s.id LIMIT 1) WHERE kind = 'episode' AND sid IS NULL")
            self.st.conn.commit()
        except sqlite3.OperationalError:
            self.backfilled = False  # series index not built yet: try again later

    # ---------- play-log pass (background, TTL) ----------
    def _pb(self, scope=DEFAULT):
        """Play-log pass of one profile (scope = id) or of everyone ("all")."""
        w, wa = ("profile_id = ? AND ", (scope,)) if scope != "all" else ("", ())
        now = time.time()
        lt = time.localtime(now)
        day0 = time.mktime(lt[:3] + (0, 0, 0, 0, 0, -1))
        since = now - DAYS * 86400
        with self.st.dblock:
            self._backfill()
            q = self._q
            totals = {}
            for key, t in (("today", day0), ("week", now - 7 * 86400), ("month", since), ("all", 0)):
                n, secs = q(f"SELECT COUNT(*), COALESCE(SUM(secs), 0) FROM plays WHERE {w}start >= ?", *wa, t)[0]
                totals[key] = {"plays": n, "secs": round(secs)}
            month = q(f"SELECT kind, item, sid, name, start, secs FROM plays WHERE {w}start >= ? ORDER BY start",
                      *wa, since)
            daily = q(f"SELECT start, secs FROM plays WHERE {w}start >= ?", *wa, now - STREAK_DAYS * 86400)
            recent = q(f"SELECT kind, item, sid, name, start, secs FROM plays {'WHERE profile_id = ? ' if wa else ''}"
                       "ORDER BY start DESC LIMIT ?", *wa, RECENT_ROWS)
            cat = {}
            for k, t in (("movies", "movies"), ("series", "series")):
                r = q(f"SELECT COUNT(*), COUNT(tmdb_id) FROM {t}")
                cat[k] = {"count": r[0][0], "tmdb": r[0][1]} if r else None

            # per-day totals (local days) for the chart, best day and streaks
            per_day = {}
            for start, secs in daily:
                d = _day(start)
                per_day[d] = per_day.get(d, 0) + secs
            days = []
            for k in range(DAYS - 1, -1, -1):
                d = _day(time.mktime(lt[:2] + (lt[2] - k, 12, 0, 0, 0, 0, -1)))
                days.append({"d": d, "secs": round(per_day.get(d, 0))})
            best = max(per_day.items(), key=lambda x: x[1]) if per_day else None
            streak = longest = run = 0
            prev = None
            for d in sorted(per_day):
                t = time.mktime(time.strptime(d, "%Y-%m-%d"))
                run = run + 1 if prev is not None and round((t - prev) / 86400) == 1 else 1
                longest = max(longest, run)
                prev = t
            if per_day:
                cur = time.mktime(lt[:3] + (12, 0, 0, 0, 0, -1))
                if _day(cur) not in per_day:
                    cur -= 86400  # nothing yet today: a streak up to yesterday still counts
                while _day(cur) in per_day:
                    streak += 1
                    cur -= 86400

            # hour-of-week heatmap (local time) and kind split over DAYS; play time split at hour edges
            heat = [[0.0] * 24 for _ in range(7)]
            split = {"live": 0.0, "movie": 0.0, "episode": 0.0}
            tops: dict[tuple, dict] = {}
            for kind, item, sid, name, start, secs in month:
                split[kind] = split.get(kind, 0.0) + secs
                t, end = start, start + secs
                while t < end:
                    tm = time.localtime(t)
                    nxt = min(end, t - (tm.tm_min * 60 + tm.tm_sec + (t % 1)) + 3600)
                    heat[tm.tm_wday][tm.tm_hour] += nxt - t
                    t = nxt if nxt > t else end
                key = self._group(kind, item, sid, name)
                g = tops.setdefault(key, {"secs": 0.0, "plays": 0, "name": name, "last": 0})
                g["secs"] += secs
                g["plays"] += 1
                if start >= g["last"]:
                    g["last"], g["name"] = start, name

            rec: dict[tuple, dict] = {}
            for kind, item, sid, name, start, secs in recent:
                key = self._group(kind, item, sid, name)
                g = rec.get(key)
                if g is None:
                    if sum(1 for k in rec if (k[0] == "live") == (kind == "live")) >= (
                            RECENT_CHANNELS if kind == "live" else RECENT_TITLES):
                        continue
                    g = rec[key] = {"name": name, "last": start, "secs": 0.0, "plays": 0,
                                    "ep": item if kind == "episode" else None}
                g["secs"] += secs
                g["plays"] += 1

            want = list(dict.fromkeys(k[:2] for k in list(rec) + list(tops) if k[1] is not None and k[0] != "live"))
            for k in want:
                if not (self.art.get(k) or {}).get("poster"):  # new, or the index had no art yet: PK lookups
                    self.art[k] = self._resolve(k)
            if len(self.art) > ART_MAX:
                self.art = {k: self.art[k] for k in want if k in self.art}

        def card(key, g):
            kind, i = key[0], key[1]
            c = {"kind": kind, "id": i, "name": g["name"], "secs": round(g["secs"]), "plays": g["plays"],
                 "last": g["last"]}
            if kind == "series":
                c["sub"] = _ep_label(g["name"])
                c["name"] = _sname(g["name"])
            return disp(c)

        rows = [card(k, g) for k, g in rec.items()]
        top = sorted(tops.items(), key=lambda x: -x[1]["secs"])
        return {
            "totals": totals,
            "days": days,
            "best_day": {"d": best[0], "secs": round(best[1])} if best else None,
            "streak": {"current": streak, "best": longest},
            "heat": [[round(x) for x in row] for row in heat],
            "split": {k: round(v) for k, v in split.items()},
            "recent_titles": [c for c in rows if c["kind"] != "live"],
            "recent_channels": [c for c in rows if c["kind"] == "live"],
            "top_titles": [card(k, g) for k, g in top if k[0] != "live"][:TOP],
            "top_channels": [card(k, g) for k, g in top if k[0] == "live"][:TOP],
            "catalog": cat,
        }

    @staticmethod
    def _group(kind, item, sid, name):
        if kind == "live":
            return ("live", int(item) if str(item).isdigit() else None, None if str(item).isdigit() else item)
        if kind == "episode":
            return ("series", sid, None) if sid else ("series", None, _sname(name))
        return ("movie", int(item) if str(item).isdigit() else None, None)

    # ---------- resume positions (player reports) ----------
    def report(self, kind, item, sid, pos, dur, pid=DEFAULT):
        """One position report of profile pid (worker thread). Name from the open source, else kept.
        A tiny position (a start before its resume seek landed, a stray early report) never replaces a real one."""
        if kind == "rec":  # dev99 recordings: their own pipeline (dvrplay.RecVod), never a movie id
            rv = getattr(self.s, "recvod", None)
            src = rv.sources.get(f"r{item}") if rv is not None else None
        else:
            src = self.s.vod.sources.get(f"e{item}" if kind == "episode" else item)
        name = src.name if src is not None else None
        with self.st.dblock:
            if pos < TINY_POS:
                old = self.st.conn.execute("SELECT pos FROM resume WHERE profile_id = ? AND kind = ? AND item = ?",
                                           (pid, kind, item)).fetchone()
                if old and old[0] >= TINY_POS:
                    return
            self.st.conn.execute(
                "INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (profile_id, kind, item) DO UPDATE SET sid = COALESCE(excluded.sid, sid), "
                "name = COALESCE(excluded.name, name), pos = excluded.pos, dur = excluded.dur, "
                "updated = excluded.updated", (pid, kind, item, sid, name, pos, dur, time.time()))
            self.st.conn.commit()
        self._changed()

    def drop_rec(self, rid):
        """dev99: a deleted recording's resume spots (every profile; worker thread)."""
        with self.st.dblock:
            self.st.conn.execute("DELETE FROM resume WHERE kind = 'rec' AND item = ?", (int(rid),))
            self.st.conn.commit()

    def _changed(self):
        self.gen += 1
        for k in [k for k in self.st.pieces if k.startswith("res:")]:
            self.st.pieces.pop(k, None)
        self.body = {}
        self.played_body = {}
        self.marks_memo = {}
        self.hist_memo = {}

    def _eps_of(self, sid):
        """{(season, ep): episode id} of series sid from the episode list shows.py holds in memory (expired too:
        ids only), else None. Never a request (remap.aerio)."""
        sh = getattr(self.s, "shows", None)
        hit = sh.infos.get(sid) if sh is not None else None
        return {(e["s"], e["n"]): e["id"] for e in hit[1]["eps"]} if hit else None

    def _aerio_ids(self, rows):
        """AerioTV rows with the ids Zapp knows now (remap.aerio): stale ids of titles Dispatcharr made again
        follow vod_remap. stats.dblock held."""
        try:
            return remap.aerio(self.st.conn, rows, self._eps_of)
        except (sqlite3.Error, KeyError, TypeError) as e:
            log.warning("AerioTV progress remap: %s", e)
            return rows

    def remap_aerio(self) -> bool:
        """After a build / episode relink moved ids: Zapp's copy of AerioTV progress follows (worker thread).
        AerioTV's App Data is never written; its next changed pull is remapped again (set_aerio). True = changed."""
        with self.st.dblock:
            c = self.st.conn
            try:
                cur = c.execute("SELECT kind, item, sid, season, ep, pos, dur, updated, done FROM aerio_progress"
                                ).fetchall()
            except sqlite3.Error:
                return False
            new = self._aerio_ids(cur)
            if sorted(new, key=repr) == sorted(cur, key=repr):
                return False
            c.execute("DELETE FROM aerio_progress")
            c.executemany("INSERT OR REPLACE INTO aerio_progress (kind, item, sid, season, ep, pos, dur, updated, done) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", new)
            c.commit()
        self._changed()
        return True

    def set_aerio(self, rows):
        """Replace the AerioTV progress rows (worker thread; sync.progress_of rows). They count for the default
        profile only (_merged). Ids Dispatcharr replaced are mapped to the new ones here (remap.aerio, Zapp's
        copy only)."""
        with self.st.dblock:
            c = self.st.conn
            rows = self._aerio_ids(list(rows))
            c.execute("DELETE FROM aerio_progress")
            c.executemany("INSERT OR REPLACE INTO aerio_progress (kind, item, sid, season, ep, pos, dur, updated, done) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            c.commit()
        self._changed()

    def _merged(self, pid=DEFAULT, cond="", *a):
        """Resume rows of profile pid (+ AerioTV progress for the default profile only), newest first.
        cond: extra SQL condition on both tables (kind / item), args a."""
        q = self._q
        # dev99: recordings (kind 'rec') keep their spot in this table too, but are no title: never in Continue
        # watching / played marks / history (asked only by kind, resume_of)
        local = q(f"SELECT kind, item, sid, name, pos, dur, updated FROM resume WHERE profile_id = ? AND "
                  f"{cond or TITLE_KINDS} ORDER BY updated DESC LIMIT 1000", pid, *a)
        aerio = q("SELECT kind, item, sid, season, ep, pos, dur, updated, done FROM aerio_progress"
                  f"{' WHERE ' + cond if cond else ''}", *a) if pid == DEFAULT else []
        rows = merged(local, aerio)
        tomb = self._tomb(pid) if rows else None
        if tomb:  # History "Remove": gone until played again (a newer row)
            rows = [r for r in rows if tomb.get((r[0], r[1]), -1) < r[6]]
        return rows

    def states(self, kind, item) -> dict:
        """{profile id: (watched, in progress, updated)} of one title, every profile that has a row for it. Same
        rules as the card marks: watched = finished or at RES_MAX. For the VOD cache. Worker thread."""
        cond = "kind = ? AND item = ?"
        out = {}
        with self.st.dblock:
            pids = {r[0] for r in self._q(f"SELECT profile_id FROM resume WHERE {cond}", kind, item)} | {DEFAULT}
            for pid in pids:
                for r in self._merged(pid, cond, kind, item):
                    done = bool(r[7] or (r[5] and r[4] / r[5] >= RES_MAX))
                    out[pid] = (done, in_progress(r), r[6] or 0)
        return out

    def _tomb(self, pid=DEFAULT):
        """{(kind, item): hidden at} History tombstones of profile pid (history.py; stats.dblock held)."""
        return {(k, i): at for k, i, at in self._q("SELECT kind, item, at FROM history_hidden WHERE profile_id = ?", pid)}

    def played(self, pid=DEFAULT) -> bytes:
        """{"m": {id: [f, updated, pos]}, "e": {id: [f, updated, sid, pos]}}; f = 1 when finished,
        else the watched share (from RES_MIN); pos = resume spot (s) when in progress, else 0
        (what /info resume would start at, for the Resume buttons). Worker thread, cached until a change."""
        b = self.played_body.get(pid)
        if b is not None:
            return b
        out = {"m": {}, "e": {}}
        with self.st.dblock:
            rows = self._merged(pid)
        for r in rows:
            kind, item, sid, _n, pos, dur, upd, done, _s, _e = r
            at = round(pos) if in_progress(r) else 0
            if done:
                f = 1
            elif dur and pos / dur >= RES_MIN:
                f = round(pos / dur, 3)
            else:
                continue
            if kind == "movie":
                out["m"][item] = [f, int(upd), at]
            else:
                out["e"][item] = [f, int(upd), sid, at]
        b = self.played_body[pid] = json.dumps(out, separators=(",", ":")).encode()
        return b

    def watch_marks(self, pid=DEFAULT) -> dict:
        """Movies/Series grid watch-status filter (?ws=): {"movie": json, "series": json}, JSON objects for
        SQLite json_each. movie: {id: 1 finished | 0 in progress} (same rule as the card check mark);
        series: {series id: finished episodes} (key = any episode started). Built from played(), cached until
        a progress change (worker thread)."""
        hit = self.marks_memo.get(pid)
        if hit is not None:
            return hit
        d = json.loads(self.played(pid))
        m = {k: 1 if v[0] >= 1 else 0 for k, v in d["m"].items()}
        s = {}
        for v in d["e"].values():
            sid = v[2]
            if sid:  # finished, or past the near-end mark (no resume spot): counts as watched
                s[str(sid)] = s.get(str(sid), 0) + (1 if v[0] >= 1 or not v[3] else 0)
        out = {"movie": json.dumps(m, separators=(",", ":")), "series": json.dumps(s, separators=(",", ":"))}
        self.marks_memo[pid] = out
        return out

    # ---------- Continue watching management: hide a title, mark watched / unwatched ----------
    @staticmethod
    def _hid_key(pid):
        return layout_prefix(pid) + "cw.hidden"  # meta; dropped with the profile (profiles.delete)

    def _hidden(self, pid):
        """{"<kind>:<id>": hidden at} of profile pid (stats.dblock held). kind: movie | series | episode."""
        r = self._q("SELECT value FROM meta WHERE key = ?", self._hid_key(pid))
        try:
            d = json.loads(r[0][0]) if r else {}
        except (TypeError, ValueError):
            d = {}
        return d if isinstance(d, dict) else {}

    def hide(self, kind, item, pid=DEFAULT):
        """Leave a title out of Continue watching (resume spot kept) until it is played again (a newer report).
        kind: movie | series (all its episodes) | episode (series unknown). Worker thread."""
        now = time.time()
        with self.st.dblock:
            d = {k: v for k, v in self._hidden(pid).items() if isinstance(v, (int, float)) and v > now - RES_KEEP}
            d[f"{kind}:{item}"] = now
            if len(d) > HIDE_MAX:
                d = dict(sorted(d.items(), key=lambda kv: kv[1])[-HIDE_MAX:])
            self.st.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                                 (self._hid_key(pid), json.dumps(d, separators=(",", ":"))))
            self.st.conn.commit()
        self._changed()

    def mark(self, items, watched, pid=DEFAULT):
        """Mark movies / episodes watched (resume row at its end) or unwatched (row at 0), newest row so it also
        beats an older AerioTV row. items: [(kind, id, sid or None)]. Worker thread."""
        now = time.time()
        with self.st.dblock:
            c = self.st.conn
            for kind, item, sid in items:
                cond = "kind = ? AND item = ?"
                durs = [r[0] for r in self._q(f"SELECT dur FROM resume WHERE profile_id = ? AND {cond}", pid, kind, item)]
                if pid == DEFAULT:
                    durs += [r[0] for r in self._q(f"SELECT dur FROM aerio_progress WHERE {cond}", kind, item)]
                dur = max([x for x in durs if x and x > 0] or [1.0])
                c.execute(
                    "INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) "
                    "VALUES (?, ?, ?, ?, NULL, ?, ?, ?) "
                    "ON CONFLICT (profile_id, kind, item) DO UPDATE SET sid = COALESCE(excluded.sid, sid), "
                    "pos = excluded.pos, dur = excluded.dur, updated = excluded.updated",
                    (pid, kind, item, sid, dur if watched else 0.0, dur, now))
            c.commit()
        self._changed()

    async def resume_list(self, pid=DEFAULT):
        """Continue watching cards of profile pid (the Catalog row; Movies / Series pages)."""
        st, kr = self.st, f"res:{pid}"
        st._kick(kr, lambda: self._res(pid))
        t = st.tasks.get(kr)
        if t and not t.done():
            await asyncio.wait([t], timeout=1.5)
        if self._eps_kick():  # next up needs episode lists: wait a moment for them (never long), then rebuild once
            await asyncio.wait([self.eps_task], timeout=EPS_WAIT)
            if self.eps_task.done():
                st._kick(kr, lambda: self._res(pid))
                t = st.tasks.get(kr)
                if t and not t.done():
                    await asyncio.wait([t], timeout=1.5)
        return (st.pieces.get(kr) or (0, None))[1] or []

    def eps_loading(self):
        """Next-up episode lists are loading in the background (the Continue watching answer may grow)."""
        return bool(self.eps_task and not self.eps_task.done())

    def _eps_kick(self):
        """Load the episode lists next up asked for (background, one series at a time, each sid at most once
        per NEXT_RETRY). True when a load runs."""
        if self.eps_task and not self.eps_task.done():
            return True
        now = time.time()
        sids = [x for x in self.need if now - self.tried.get(x, 0) > NEXT_RETRY][:RES_N]
        self.need.clear()
        shows = getattr(self.s, "shows", None)
        if not sids or not shows:
            return False
        for x in sids:
            self.tried[x] = now
        if len(self.tried) > 2000:
            self.tried = {k: v for k, v in self.tried.items() if now - v < NEXT_RETRY}

        async def run():
            for x in sids:
                try:
                    await shows._info(x)
                except Exception as e:
                    log.debug("next up: episode list of %s: %s", x, e)
            for k in [k for k in self.st.pieces if k.startswith("res:")]:
                self.st.pieces.pop(k, None)
            self.body = {}

        self.eps_task = asyncio.create_task(run())
        return True

    def resume_of(self, kind, item, pid=DEFAULT):
        """{"pos", "dur"} when the title is in progress for profile pid, else None (worker thread)."""
        with self.st.dblock:
            r = self._merged(pid, "kind = ? AND item = ?", kind, item)
        if r and in_progress(r[0]):
            return {"pos": round(r[0][4]), "dur": round(r[0][5])}
        return None

    def _res(self, pid=DEFAULT):
        """Continue watching cards of pid. 1.1.2: a change during the build (gen moved) -> built once more."""
        g = self.gen
        out = self._res_once(pid)
        if self.gen != g:
            out = self._res_once(pid)
        return out

    def _res_once(self, pid=DEFAULT):
        now = time.time()
        with self.st.dblock:
            q = self._q
            q("DELETE FROM resume WHERE updated < ?", now - RES_KEEP)
            shows = getattr(self.s, "shows", None)
            rows = by_activity(self._merged(pid), shows.eps if shows else None)
            hid = self._hidden(pid)
            fin, eprow = {}, {}  # series id -> finished episode ids; episode id -> its row
            for r in rows:
                if r[0] == "episode" and r[2]:
                    eprow[r[1]] = r
                    if r[7]:
                        fin.setdefault(r[2], set()).add(r[1])
            out, seen = [], set()
            per = {"movie": 0, "episode": 0}  # cards per kind, RES_N each
            for r in rows:
                kind, item, sid, name, pos, dur, upd, done, season, ep = r
                key = ("series", sid) if kind == "episode" else ("movie", item)
                if kind == "episode" and not sid:
                    key = ("episode", item)
                if key in seen:
                    continue
                seen.add(key)  # latest row per title
                ck = "movie" if kind == "movie" else "episode"
                if per[ck] >= RES_N:
                    continue
                nxt = None
                if not in_progress(r):
                    # a finished latest episode: the series' next one, when its episode list is known
                    if not (kind == "episode" and sid and done):
                        continue
                    info = shows.infos.get(sid) if shows else None
                    if not info:
                        self.need.add(sid)
                        continue
                    lst = [e for e in info[1]["eps"] if e["s"]]
                    nid = next_up([e["id"] for e in lst], fin.get(sid, ()), item)
                    if nid is None:
                        continue
                    nxt = next(e for e in lst if e["id"] == nid)
                h = hid.get(f"{key[0]}:{key[1]}")
                if isinstance(h, (int, float)) and h >= upd:  # hidden, not played since
                    continue
                if nxt:
                    nr = eprow.get(nxt["id"])
                    at = nr and in_progress(nr)
                    c = {"kind": "episode", "id": nxt["id"], "sid": sid, "next": not at, "updated": upd,
                         "pos": round(nr[4]) if at else 0, "dur": round(nr[5] if at else nxt.get("dur") or 0),
                         "name": info[1].get("name") or (_sname(name) if name else None),
                         "sub": f"S{nxt['s']}E{nxt['n']}" + (f" · {nxt['name']}" if nxt.get("name") else "")}
                    out.append(c)
                    per[ck] += 1
                    if min(per.values()) >= RES_N:
                        break
                    continue
                c = {"kind": kind, "id": item, "pos": round(pos), "dur": round(dur), "updated": upd}
                if kind == "episode":
                    c["sid"] = sid
                    c["name"] = _sname(name) if name else None
                    c["sub"] = _ep_label(name)
                    if not c["sub"]:  # AerioTV row: label from the episode list, else its season/episode
                        e = shows.eps.get(item) if shows else None
                        if e:
                            c["sub"] = f"S{e['s']}E{e['n']}" + (f" · {e['name']}" if e.get("name") else "")
                        elif season or ep:
                            c["sub"] = f"S{season}E{ep}"
                elif name:
                    c["name"] = name
                out.append(c)
                per[ck] += 1
                if min(per.values()) >= RES_N:
                    break
            for c in out:
                k = ("series", c["sid"]) if c["kind"] == "episode" and c.get("sid") else (c["kind"], c["id"])
                a = self.art.get(k)
                if a is None or "overview" not in a:
                    a = self.art[k] = {**self._resolve(k), **self._text(k)}
                for f in ("name", "year", "poster", "backdrop", "overview", "genres"):
                    if a.get(f) and not c.get(f):
                        c[f] = a[f]
                disp(c)  # display title (titles.py); ids stay the keys
            self.st.conn.commit()
        return out

    def _text(self, key):
        kind, i = key
        if kind not in ("movie", "series"):
            return {"overview": ""}
        r = self._q(f"SELECT tmdb_id, genres FROM {'movies' if kind == 'movie' else 'series'} WHERE id = ?", i)
        if not r:
            return {"overview": ""}
        tid, g = r[0]
        _, _, _, ov, tg = self._tmdb_text(f"tmdb:{'movie' if kind == 'movie' else 'tv'}:{tid}") if tid else (
            0, 0, 0, "", [])
        return {"overview": ov, "genres": (tg or [x for x in (g or "").split("|") if x])[:3]}

    # ---------- popular (billboard + Popular row) ----------
    def _popular(self):
        out, warm = [], []
        with self.st.dblock:
            for kind, table, cat, tk in (("movie", "movies", self.s.catalog, "movie"),
                                         ("series", "series", self.s.series, "tv")):
                order = cat.k.sorts["popular"]
                ry = "ryear" if kind == "series" else "NULL"
                cut = recent_cutoff(self._q(f"SELECT MIN(added) FROM {table}")[0][0])
                rows = self._q(f"SELECT id, name, year, rating, poster, tmdb_id, genres, added, {ry} FROM {table} "
                               f"WHERE pop IS NOT NULL ORDER BY {order} LIMIT ?", POP_N)
                for r in rows:
                    tid = r[5]
                    has, *art = self._tmdb_text(f"tmdb:{tk}:{tid}") if tid else (True, None, None, "", [])
                    if tid and not has:
                        warm.append((tk, tid))
                    out.append(slide(kind, r, art, cut))
        # movies and series alternate
        mv = [x for x in out if x["kind"] == "movie"]
        sr = [x for x in out if x["kind"] == "series"]
        mixed = [x for pair in zip(mv, sr) for x in pair] + mv[len(sr):] + sr[len(mv):]
        return {"items": mixed, "warm": warm}

    async def _warm(self, keys):
        """TMDB details for popular titles without a cache row: a few, slow, then a fresh popular pass."""
        tm = getattr(self.s, "tmdb", None)
        if not tm or not tm.on:
            return
        for tk, tid in keys:
            await tm.slot(2 if self.s.vod.busy() else 4)
            try:
                if tk == "movie":
                    t = await tm._tmdb(f"tmdb:movie:{tid}", f"/movie/{tid}",
                                       {"append_to_response": "credits,release_dates", "language": "en-US"},
                                       tm._trim_movie)
                    if t and self.s.catalog:
                        self.s.catalog.note(tid, t)
                else:
                    await self.s.shows._tv(tid)
            except Exception as e:  # never str(e): it can hold the request URL
                log.debug("warm %s: %s", tid, type(e).__name__)
        self.st.pieces.pop("hero", None)

    # ---------- now playing (in memory, every answer) ----------
    def _channels(self):
        ch = self.s.channels
        if self.chans[0] != ch.fetched:
            data = ch.data or {}
            self.chans = (ch.fetched, {c["id"]: c for c in data.get("channels", ())})
        return self.chans[1]

    def _programme(self, cid, now):
        g = getattr(self.s, "guide", None)
        progs = g and g.data and g.data.get(str(cid))
        if not progs:
            return None
        iso = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now))
        for p in progs:
            if p["start"][:19] <= iso < p["end"][:19]:
                return {"title": p["title"], "start": p["start"], "end": p["end"]}
        return None

    def _playing(self):
        now = time.time()
        chans = self._channels()
        out, missing = [], []
        v = self.s.vod
        for sk, src in list(v.sources.items()):
            if src.closed:
                continue
            mid = src.mid  # sk: the title, or (title, viewer) for a second player of it
            ep = isinstance(mid, str)
            i = int(mid[1:]) if ep else mid
            job = v.jobs.get(sk)
            o = self.st.open.get(f"v:{mid}")
            row = {"kind": "episode" if ep else "movie", "id": i, "name": src.name,
                   "since": o[3] if o else now, "mode": job.mode if job else "direct",
                   "paused": bool(job and job.paused), "idle": round(now - v.seen.get(sk, now), 1)}
            if job:  # HLS: the player asks for segments a little ahead of what it shows
                row["pos"] = job.req * SEG
            keys = [("episode" if ep else "movie", i)]
            if ep:
                e = getattr(self.s, "shows", None) and self.s.shows.eps.get(i)
                sid = (e or {}).get("sid") or (o[5] if o and len(o) > 5 else None)
                row.update(series=_sname(src.name), sub=_ep_label(src.name), sid=sid)
                if sid:
                    keys.append(("series", sid))
            for k in keys:
                a = self.art.get(k)
                if a is None:
                    missing.append(k)
                    continue
                for f in ("poster", "backdrop", "year", "dur"):
                    if a.get(f) and not row.get(f):
                        row[f] = a[f]
            out.append(row)
        for uuid, job in list(self.s.live.jobs.items()):
            cid = self.st._chan_id(uuid)
            c = chans.get(cid) or {}
            out.append({"kind": "live", "id": cid, "name": c.get("name") or job.name, "number": c.get("number"),
                        "logo": f"/api/logo/{c['logo_id']}" if c.get("logo_id") else None,
                        "since": job.started, "viewers": len(job.viewers), "ready": job.caught_up,
                        "fail": (job.fail or {}).get("reason"), "programme": self._programme(cid, now)})
        return out, missing

    def _resolve_many(self, keys):
        with self.st.dblock:
            for k in keys:
                self.art[k] = self._resolve(k)

    async def response_body(self, pop=False, scope=DEFAULT, pid=DEFAULT) -> bytes:
        """pop: include the popular list (changes slowly; the page asks for it once a minute).
        scope: play-log numbers of profile id | "all"; pid: whose Continue watching row (always one profile)."""
        at, body = self.body.get((scope, pid)) or (0.0, None)
        if body is not None and time.time() - at < BODY_TTL:
            return body[1] if pop else body[0]
        st = self.st
        kp, kr = f"pb:{scope}", f"res:{pid}"
        st._kick(kp, lambda: self._pb(scope))
        st._kick("hero", self._popular)
        st._kick(kr, lambda: self._res(pid))
        if self.s.channels.data is None:
            st._kick("ch", self.s.channels.get)  # channel names/logos: SQLite cache (or Dispatcharr) once
        playing, missing = self._playing()
        if missing and not (self.art_task and not self.art_task.done()):
            self.art_task = asyncio.create_task(asyncio.to_thread(self._resolve_many, missing))
        pending = [t for t in (st.tasks.get(kp), st.tasks.get("hero"), st.tasks.get(kr), self.art_task)
                   if t and not t.done()]
        if pending:
            first = not all(k in st.pieces for k in (kp, "hero", kr))
            await asyncio.wait(pending, timeout=1.5 if first else 0.2)
            if missing and self.art_task and self.art_task.done():
                playing, _ = self._playing()
        self._eps_kick()  # next up: missing episode lists load in the background, the row is rebuilt after
        pb = (st.pieces.get(kp) or (0, None))[1] or {}
        chans = self._channels()
        tnow = time.time()
        for c in pb.get("recent_channels", ()):  # Live cards on the Catalog tab: what is on now
            c["programme"] = self._programme(c["id"], tnow)
        for c in pb.get("recent_channels", ()) + pb.get("top_channels", ()):
            ch = chans.get(c["id"]) or {}
            c["logo"] = f"/api/logo/{ch['logo_id']}" if ch.get("logo_id") else None
            c["name"] = ch.get("name") or c["name"]
            c["number"] = ch.get("number")
        for c in pb.get("recent_titles", ()) + pb.get("top_titles", ()):
            a = self.art.get((c["kind"], c["id"])) or {}
            c["poster"], c["backdrop"], c["year"] = a.get("poster"), a.get("backdrop"), a.get("year")
            if a.get("name"):
                c["name"] = a["name"]
        hero = (st.pieces.get("hero") or (0, None))[1] or {}
        warm = hero.get("warm")
        if warm and time.time() - self.warm_at > WARM_EVERY and not (self.warm_task and not self.warm_task.done()):
            self.warm_at = time.time()
            self.warm_task = asyncio.create_task(self._warm(warm[:2 * POP_N]))
        catalog = dict(pb.get("catalog") or {})
        catalog["channels"] = len(chans) if self.s.channels.data else None
        idx = st._index()
        out = {"now": time.time(), "playing": playing, "ready": bool(pb), "index": idx,
               **{k: v for k, v in pb.items() if k != "catalog"}, "catalog": catalog,
               "resume": (st.pieces.get(kr) or (0, None))[1] or [], "profile": scope}
        enc = lambda o: json.dumps(o, separators=(",", ":")).encode()  # noqa: E731
        body = (enc(out), enc({**out, "popular": hero.get("items") or []}))
        if len(self.body) > 40:
            self.body.clear()
        self.body[(scope, pid)] = (time.time(), body)
        return body[1] if pop else body[0]
