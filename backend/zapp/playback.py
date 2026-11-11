"""Dashboard Catalog tab (playback page): GET /api/playback.

Same rules as stats.py: nothing here sits on the playback path. Work runs
only while someone polls. The play-log part (rows, charts, rankings, artwork
lookups) is one background pass on the stats SQLite connection, cached for
TTL["pb"] and dropped when a play is logged; "now playing" is read from the
in-memory job tables on every (3 s cached) answer. Artwork is resolved from
local tables only (catalog index, TMDB cache rows, channel list) and sent as
zapp image URLs, so the browser never talks to an outside host.
"""
import asyncio
import json
import logging
import re
import sqlite3
import time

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
PATH_RE = re.compile(r"^/?[A-Za-z0-9_-]{4,64}\.(jpg|jpeg|png)$")


def _img(kind, p):
    return f"/api/vod/image/{kind}/{p.lstrip('/')}" if isinstance(p, str) and PATH_RE.match(p) else None


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _sname(name):
    """Series name of an episode play name ("Series · S1E2 · Title")."""
    return (name or "").split(" · ", 1)[0]


def _ep_label(name):
    parts = (name or "").split(" · ", 1)
    return parts[1] if len(parts) > 1 else ""


class Playback:
    def __init__(self, stats):
        self.st = stats
        self.s = stats.s
        self.art: dict[tuple, dict] = {}  # (kind, id) -> artwork/meta, from local tables
        self.art_task = None
        self.body: tuple[float, bytes | None] = (0.0, None)
        self.backfilled = False
        self.chans: tuple[float, dict] = (-1.0, {})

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
    def _pb(self):
        now = time.time()
        lt = time.localtime(now)
        day0 = time.mktime(lt[:3] + (0, 0, 0, 0, 0, -1))
        since = now - DAYS * 86400
        with self.st.dblock:
            self._backfill()
            q = self._q
            totals = {}
            for key, t in (("today", day0), ("week", now - 7 * 86400), ("month", since), ("all", 0)):
                n, secs = q("SELECT COUNT(*), COALESCE(SUM(secs), 0) FROM plays WHERE start >= ?", t)[0]
                totals[key] = {"plays": n, "secs": round(secs)}
            month = q("SELECT kind, item, sid, name, start, secs FROM plays WHERE start >= ? ORDER BY start", since)
            daily = q("SELECT start, secs FROM plays WHERE start >= ?", now - STREAK_DAYS * 86400)
            recent = q("SELECT kind, item, sid, name, start, secs FROM plays ORDER BY start DESC LIMIT ?",
                       RECENT_ROWS)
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
            return c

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
        for mid, src in list(v.sources.items()):
            if src.closed:
                continue
            ep = isinstance(mid, str)
            i = int(mid[1:]) if ep else mid
            job = v.jobs.get(mid)
            o = self.st.open.get(f"v:{mid}")
            row = {"kind": "episode" if ep else "movie", "id": i, "name": src.name,
                   "since": o[3] if o else now, "mode": job.mode if job else "direct",
                   "paused": bool(job and job.paused), "idle": round(now - v.seen.get(mid, now), 1)}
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

    async def response_body(self) -> bytes:
        at, body = self.body
        if body is not None and time.time() - at < BODY_TTL:
            return body
        st = self.st
        st._kick("pb", self._pb)
        if self.s.channels.data is None:
            st._kick("ch", self.s.channels.get)  # channel names/logos: SQLite cache (or Dispatcharr) once
        playing, missing = self._playing()
        if missing and not (self.art_task and not self.art_task.done()):
            self.art_task = asyncio.create_task(asyncio.to_thread(self._resolve_many, missing))
        pending = [t for t in (st.tasks.get("pb"), self.art_task) if t and not t.done()]
        if pending:
            await asyncio.wait(pending, timeout=1.5 if "pb" not in st.pieces else 0.2)
            if missing and self.art_task and self.art_task.done():
                playing, _ = self._playing()
        pb = (st.pieces.get("pb") or (0, None))[1] or {}
        chans = self._channels()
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
        catalog = dict(pb.get("catalog") or {})
        catalog["channels"] = len(chans) if self.s.channels.data else None
        idx = st._index()
        out = {"now": time.time(), "playing": playing, "ready": bool(pb), "index": idx,
               **{k: v for k, v in pb.items() if k != "catalog"}, "catalog": catalog}
        body = json.dumps(out, separators=(",", ":")).encode()
        self.body = (time.time(), body)
        return body
