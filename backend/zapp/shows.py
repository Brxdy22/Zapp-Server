"""Series pages: Dispatcharr series + episodes merged with TMDB tv data
(optional, TMDB_KEY), plus episode lookups for the VOD player.

Dispatcharr: /api/vod/series/<id>/provider-info/ gives the series with its
episodes grouped by season for the best M3U relation (priority order),
container extension per episode, and the relation's category. It is DB-only
when the episodes were fetched before (refresh_interval keeps it that way for
refresh_hours(): 6 h for a series airing now, 168 h otherwise); a series never opened in Dispatcharr is fetched from the
provider once (Dispatcharr's own UI does the same). When the index counts more episodes than that list,
the other relations (?relation_id=) fill the gaps (dev128). Episodes play through
/proxy/vod/episode/<uuid>?m3u_account_id=<the first account that lists the episode>.

TMDB: /tv/<id> (aggregate cast, content rating) and /tv/<id>/season/<n>
(episode names, stills, plots, runtimes), cached 7 days.
"""
import asyncio
import datetime
import logging
import re
import sqlite3
import time

from . import remap
from .backstop import Gone
from .body import Body
from .titles import disp
from .quality import page as qpage
from .trailer import of_props
from .tmdb import CAST_MAX, TMDB_WAIT, TV_TTL, _num, _tid, _year

log = logging.getLogger("zapp.shows")

INFO_TTL = 900  # Dispatcharr episode list kept in memory
REFRESH_H = 168  # Dispatcharr refreshes a series' episodes from the provider after this many hours...
ACTIVE_H = 6  # ...or this many for a series airing now (weekly shows: new episodes within hours, not a week)
ACTIVE_DAYS = 30  # "airing now": an episode aired (or airs) within this many days
FORCE_GAP = 60  # s between two forced refreshes of one series ("Refresh episodes")
REL_MAX = 4  # other relations read when the best one lists fewer episodes than the index (dev128)
COUNT_WAIT = 3  # s for Dispatcharr's live episode count; no answer: the index count alone
REFRESHED_S = 1.5  # provider-info slower than this refreshed from the provider: read the count again
AUTO_GAP = 6 * 3600  # s between two automatic completeness refreshes of one series
FORCE_ANY = 5  # s between two forced refreshes of any series (provider + Dispatcharr rate limits)
# dev135 quick series pages: an expired episode list answers at once while a new one loads in the background
# (stale-while-revalidate). A first fetch (nothing in memory) takes Dispatcharr's stored list (refresh_interval
# BLOCK_H: a provider fetch only for a series Dispatcharr never fetched); when its last refresh is older than
# refresh_hours(), the real refresh follows in the background (the page asks once more, "pending", for a series
# airing now; Dispatcharr's last_refreshed is the series row's updated_at, often older than its episode refresh).
BLOCK_H = 87600
BG_GAP = 60  # s between two background refreshes of one series (a failing Dispatcharr is not hammered)
EP_NAME = re.compile(r"\bS\d{1,3}\s*E\d{1,4}\b\s*[-:.]?\s*(.*)$", re.I)
TMDB_IMG = re.compile(r"image\.tmdb\.org/t/p/[^/]+/([A-Za-z0-9_-]{4,64}\.(?:jpg|jpeg|png))")


def _ep_name(name, n):
    """'XX - Show (2020) - S01E02 - Title' -> 'Title' (or 'Episode 2')."""
    m = EP_NAME.search(name or "")
    t = (m.group(1) if m else name or "").strip(" -")
    return t or (f"Episode {n}" if n else (name or "").strip())


def _tmdb_file(url):
    m = TMDB_IMG.search(url or "")
    return f"/{m.group(1)}" if m else None


def _day(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def refresh_hours(airs=(), tmdb_last="", tmdb_status="", today=None):
    """Dispatcharr refresh_interval for a series: ACTIVE_H when the newest known episode (Dispatcharr air
    dates, TMDB last air date) is within ACTIVE_DAYS of today (a future date counts: a listed upcoming
    episode), or TMDB says it is still running and aired within 3 x ACTIVE_DAYS (a mid-season break);
    REFRESH_H otherwise (ended, old or no dates at all)."""
    today = today or datetime.date.today()
    days = [d for d in (_day(a) for a in [*airs, tmdb_last]) if d]
    if not days:
        return REFRESH_H
    age = (today - max(days)).days
    if age <= ACTIVE_DAYS:
        return ACTIVE_H
    if tmdb_status in ("Returning Series", "In Production") and age <= 3 * ACTIVE_DAYS:
        return ACTIVE_H
    return REFRESH_H


def _label(e):
    return f"S{e['s']} E{e['n']}" if e["s"] else f"Special {e['n']}"


class Shows:
    def __init__(self, dc, db, tmdb, catalog):
        self.dc = dc
        self.db = db
        self.tmdb = tmdb
        self.catalog = catalog  # local series index
        self.infos: dict[int, tuple[float, dict]] = {}
        self.eps: dict[int, dict] = {}  # episode id -> its entry (from the last series info)
        self.inflight: dict[int, asyncio.Future] = {}
        self.bodies: dict[str, tuple[float, Body]] = {}
        self.forced: dict[int, float] = {}  # sid -> last "Refresh episodes"
        self.forced_any = 0.0
        self.auto: dict[int, float] = {}  # sid -> last automatic refresh of an incomplete list
        self.keyed: set = set()  # episode ids written to ep_keys this run
        self.on_relink = None  # main.py: drop Continue watching / History copies after episode marks moved
        self.rels = None  # main.py: Sources._series_rels (sid -> [{account, name, rel}], Dispatcharr order)
        self.on_eplist = None  # main.py: Sources.seed (sid, account, {episode id: ext}) -> no second list fetch
        self.bg: dict[int, bool] = {}  # dev135: sid -> background list refresh running (True: page says pending)
        self.bg_at: dict[int, float] = {}  # sid -> last background refresh start

    # ---------- Dispatcharr ----------
    async def _info(self, sid: int, stale: bool = True):
        """Trimmed series info with episodes in play order, or None (unknown series). dev135: an expired list
        answers now (stale=True) and is refreshed in the background."""
        hit = self.infos.get(sid)
        if hit and time.time() - hit[0] < INFO_TTL:
            return hit[1]
        if hit and stale:
            self._bg(sid, lambda: self._fetch(sid), False)
            return hit[1]
        fut = self.inflight.get(sid)
        if fut:
            return await asyncio.shield(fut)
        fut = self.inflight[sid] = asyncio.get_running_loop().create_future()
        try:
            out = await self._fetch(sid, cold=True)
            fut.set_result(out)
            return out
        except Exception as e:
            fut.set_exception(e)
            fut.exception()
            raise
        finally:
            self.inflight.pop(sid, None)

    def _bg(self, sid, fetch, pending: bool) -> bool:
        """dev135: run fetch() (a list refresh) in the background, one per series at a time and BG_GAP s apart.
        When the list it brings differs, the page body goes (next ask builds it new). False: not started."""
        now = time.time()
        if sid in self.bg or now - self.bg_at.get(sid, 0) < BG_GAP:
            return False
        self.bg[sid] = pending
        self.bg_at[sid] = now
        if len(self.bg_at) > 500:
            self.bg_at = {k: v for k, v in self.bg_at.items() if now - v < BG_GAP}
        old = self.infos.get(sid)
        old = old and [(e["id"], e["name"], e["air"]) for e in old[1]["eps"]]

        async def run():
            try:
                new = await fetch()
                if new is None or [(e["id"], e["name"], e["air"]) for e in new["eps"]] != old:
                    self._drop_body(sid)
            except Exception as e:
                log.info("series %s: background episode refresh failed: %s", sid, type(e).__name__)
            finally:
                if self.bg.pop(sid, None):
                    self._drop_body(sid)  # the page asked to come back: never a pending body left behind

        asyncio.ensure_future(run())
        return True

    def _drop_body(self, sid):
        self.bodies.pop(f"s{sid}", None)

    def _hours(self, sid):
        """refresh_hours() from what is known without a request: the last episode list (even an expired
        one) and the TMDB tv data in the cache."""
        old = self.infos.get(sid)
        airs = [e["air"] for e in old[1]["eps"] if e.get("air")] if old else []
        tid = old and old[1]["tmdb_id"]
        if not tid:
            row = self.db.execute("SELECT tmdb_id FROM series WHERE id=?", (sid,)).fetchone()
            tid = row[0] if row else None
        t = tid and self.tmdb.on and self.tmdb._cached(f"tmdb:tv:{tid}", TV_TTL * 4)
        t = t if isinstance(t, dict) else {}
        return refresh_hours(airs, t.get("last") or "", t.get("status") or "")

    @staticmethod
    def _eps(d, acct):
        """Episodes of one provider-info answer, each tagged with the account that has it."""
        eps = []
        for k, lst in (d.get("episodes") or {}).items():
            for e in lst or []:
                if not e.get("id") or not e.get("uuid"):
                    continue
                s = e.get("season_number")
                s = int(s) if s is not None else int(k) if str(k).isdigit() else 0
                n = e.get("episode_number") or 0
                eps.append({"id": e["id"], "uuid": e["uuid"], "s": s, "n": n, "name": _ep_name(e.get("name"), n),
                            "plot": e.get("plot") or e.get("description") or "", "air": e.get("air_date") or "",
                            "dur": e.get("duration_secs") or None, "ext": (e.get("container_extension") or "").lower(),
                            "img": bool(e.get("movie_image")), "account": acct, "accts": [acct] if acct else []})
        return eps

    def _want(self, sid):
        """Episode count of the series in the local index (0 = unknown)."""
        try:
            row = self.db.execute("SELECT eps FROM series WHERE id=?", (sid,)).fetchone()
        except sqlite3.Error:
            return 0
        return row[0] if row and row[0] else 0

    async def _live(self, sid):
        """Episode count Dispatcharr holds for the series now, over all relations (0 = unknown). The index
        count is rebuilt once a day, so a new episode of a backup relation only shows here."""
        try:
            x = await self.dc.get(f"/api/vod/series/{sid}/", timeout=COUNT_WAIT)
            return int(x.json().get("episode_count") or 0) if x.status_code == 200 else 0
        except Exception as e:
            log.info("series %s: episode count failed: %s", sid, e)
            return 0

    async def _rel_eps(self, sid, r, params):
        """(account, episodes) of one other relation (relation_id), or None when it fails."""
        try:
            x = await self.dc.get(f"/api/vod/series/{sid}/provider-info/", params={**params, "relation_id": r["rel"]},
                                  timeout=90)
            if x.status_code != 200:
                return None
            return r["account"], self._eps(x.json(), r["account"])
        except Exception as e:
            log.info("series %s: episodes of relation %s failed: %s", sid, r.get("rel"), e)
            return None

    async def _merge(self, sid, acct, eps, params):
        """dev128: Dispatcharr's provider-info lists only the best relation's episodes. When the index or
        Dispatcharr counts more episodes than that, the other relations (up to REL_MAX, in parallel) add the ones it lacks: same
        episode id first, else same season + episode number; the best relation stays the base. Each episode
        keeps the accounts that list it (play from the first)."""
        try:
            rels = await self.rels(sid)
        except Exception as e:
            log.info("series %s: relation list failed: %s", sid, e)
            return eps
        others = [r for r in rels or [] if r.get("account") != acct][:REL_MAX]
        if not others:
            return eps
        got = await asyncio.gather(*(self._rel_eps(sid, r, params) for r in others))
        byid = {e["id"]: e for e in eps}
        byse = {}
        for e in eps:
            byse.setdefault((e["s"], e["n"]), e)
        for g in got:
            if not g:
                continue
            a, lst = g
            if self.on_eplist:
                self.on_eplist(sid, a, {e["id"]: e["ext"] for e in lst})
            for e in lst:
                have = byid.get(e["id"]) or (byse.get((e["s"], e["n"])) if e["n"] else None)
                if have is not None:
                    if have["id"] == e["id"] and a not in have["accts"]:
                        have["accts"].append(a)
                    continue
                eps.append(e)
                byid[e["id"]] = e
                byse.setdefault((e["s"], e["n"]), e)
        return eps

    async def _fetch(self, sid, force=False, cold=False):
        """cold (dev135): Dispatcharr's stored list now; when its last refresh is due, the real one follows in
        the background (_bg, page pending)."""
        params = ({"force_refresh": "true"} if force else {"refresh_interval": BLOCK_H} if cold
                  else {"refresh_interval": self._hours(sid)})
        count = asyncio.ensure_future(self._live(sid)) if self.rels else None  # beside provider-info
        t0 = time.monotonic()
        try:
            r = await self.dc.get(f"/api/vod/series/{sid}/provider-info/", params=params, timeout=120 if force else 90)
            if r.status_code in (400, 404):
                return None
            r.raise_for_status()
        except BaseException:
            if count:
                count.cancel()
            raise
        # a slow or forced answer means Dispatcharr asked the provider: the count read beside it may be old
        refreshed = force or time.monotonic() - t0 > REFRESHED_S
        d = r.json()
        cp = d.get("custom_properties") or {}
        acct = (d.get("m3u_account") or {}).get("id")
        eps = self._eps(d, acct)
        if acct and self.on_eplist:
            self.on_eplist(sid, acct, {e["id"]: e["ext"] for e in eps})
        if count:
            want = self._want(sid)
            if len(eps) < want:
                count.cancel()  # the index already says merge
            else:
                if refreshed:
                    count.cancel()
                    count = self._live(sid)
                want = max(want, await count)
            if len(eps) < want:
                eps = await self._merge(sid, acct, eps, params)
        eps.sort(key=lambda e: (e["s"] == 0, e["s"], e["n"], e["id"]))  # specials last
        bd = cp.get("backdrop_path") or []
        out = {
            "id": sid, "name": d.get("name") or "", "plot": d.get("description") or "", "year": d.get("year"),
            "genre": d.get("genre") or "", "rating": _num(d.get("rating")), "tmdb_id": _tid(d.get("tmdb_id")),
            "account": acct, "cover": _tmdb_file((d.get("cover") or {}).get("url")),
            "backdrop": _tmdb_file(bd[0] if isinstance(bd, list) and bd else bd if isinstance(bd, str) else ""),
            "release": cp.get("releaseDate") or "", "eps": eps, "trailer": of_props(cp),
        }
        for i, e in enumerate(eps):
            self.eps[e["id"]] = {**e, "sid": sid, "sname": out["name"], "year": out["year"],
                                 "account": e.get("account") or acct, "i": i}
        if len(self.eps) > 50000:
            self.eps.clear()
        if len(self.infos) > 500:
            self.infos.clear()
        self.infos[sid] = (time.time(), out)
        self._relink(sid, eps)
        if cold and self._due(sid, d.get("last_refreshed")):
            # the page re-asks only for a series airing now (new episodes likely); others just refresh quietly
            self._bg(sid, lambda: self._fetch(sid), self._hours(sid) == ACTIVE_H)
        return out

    def _due(self, sid, last) -> bool:
        """dev135: after a cold fetch: is Dispatcharr's last refresh of the series (its updated_at) older than
        refresh_hours()? Unknown: yes."""
        try:
            at = datetime.datetime.fromisoformat(str(last).replace("Z", "+00:00"))
            if at.tzinfo is None:
                at = at.replace(tzinfo=datetime.timezone.utc)
        except (TypeError, ValueError):
            return True
        age = (datetime.datetime.now(datetime.timezone.utc) - at).total_seconds()
        return age > self._hours(sid) * 3600

    def _relink(self, sid, eps):
        """Episode marks of this series under episode ids it no longer lists (made again under new ids) follow
        the episode with the same season + episode number (remap.episodes). Two small local queries, no request."""
        try:
            m = remap.episodes(self.db, sid, eps)
            if m:
                self.bodies.clear()
                if self.on_relink:
                    self.on_relink(m)
        except sqlite3.Error as e:
            log.warning("episode relink of series %s: %s", sid, e)

    def drop_moved(self, sids):
        """dev77: series ids Dispatcharr made again (remap): their episode lists, episodes and bodies go, so an
        old id asks Dispatcharr (404 -> backstop follow) instead of answering from memory for up to INFO_TTL."""
        sids = set(sids)
        if not sids:
            return 0
        n = sum(1 for s in sids if self.infos.pop(s, None) is not None)
        for eid in [e for e, v in self.eps.items() if v.get("sid") in sids]:
            self.eps.pop(eid, None)
        self.bodies.clear()
        return n

    def _ep_key(self, e):
        """ep_keys row (episode id -> series, season, episode) for a played episode: once per id and run."""
        eid, sid = e.get("id"), e.get("sid")
        if not sid or eid in self.keyed or e.get("s") is None or not e.get("n"):
            return
        try:
            self.db.execute("INSERT OR REPLACE INTO ep_keys (id, sid, season, ep, at) VALUES (?, ?, ?, ?, ?)",
                            (eid, sid, e["s"], e["n"], time.time()))
            self.db.commit()
            self.keyed.add(eid)
        except sqlite3.Error as ex:
            log.debug("ep_keys: %s", ex)

    async def episode(self, eid: int):
        """Episode entry (adds sid/sname/account/i), or None."""
        e = self.eps.get(eid)
        hit = e and self.infos.get(e["sid"])
        if e and hit and time.time() - hit[0] < INFO_TTL:
            return e
        if e:
            await self._info(e["sid"])
            return self.eps.get(eid)
        r = await self.dc.get(f"/api/vod/episodes/{eid}/")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        d = r.json()
        sid = (d.get("series") or {}).get("id")
        if sid:
            await self._info(sid)
        e = self.eps.get(eid)
        if e is None and d.get("uuid"):  # not in the best relation's list: Dispatcharr picks the provider
            n = d.get("episode_number") or 0
            e = {"id": eid, "uuid": d["uuid"], "s": d.get("season_number") or 0, "n": n,
                 "name": _ep_name(d.get("name"), n), "dur": d.get("duration_secs"), "ext": "", "sid": sid,
                 "sname": (d.get("series") or {}).get("name") or "", "year": None, "account": None, "i": None}
        return e

    def _title(self, e):
        """TMDB episode name when its season was opened before (no request), else Dispatcharr's."""
        info = self.infos.get(e.get("sid"))
        tid = info and info[1]["tmdb_id"]
        if tid and self.tmdb.on:
            s = self.tmdb._cached(f"tmdb:season:{tid}:{e['s']}", TV_TTL)
            t = isinstance(s, dict) and (s.get("episodes") or {}).get(str(e["n"]))
            if t and t.get("name"):
                return t["name"]
        return e.get("name") or ""

    async def play_meta(self, eid: int):
        """(movie-like dict, relation) for vod.Source."""
        e = await self.episode(eid)
        if e is None:
            raise Gone("episode not found")
        self._ep_key(e)
        title = self._title(e)
        name = f"{e['sname']} · {_label(e)}" + (f" · {title}" if title else "")
        folder = f"{e['sname']} S{e['s'] or 0:02}E{e['n'] or 0:02}" if e["sname"] else ""  # VOD cache folder
        return ({"id": f"e{eid}", "uuid": e["uuid"], "name": name, "folder": folder, "year": e.get("year"),
                 "duration_secs": e.get("dur"), "sid": e.get("sid")},
                {"account": e.get("account"), "stream_id": None, "ext": e.get("ext") or "",
                 "exts": [e["ext"]] if e.get("ext") else []})

    async def nav(self, eid: int) -> dict:
        """Series, label and next/previous episode for the player (not cached with the probe)."""
        e = await self.episode(eid)
        if e is None:
            return {}
        out = {"series": e.get("sid"), "sname": e.get("sname"), "season": e.get("s"), "label": _label(e),
               "title": self._title(e),
               "next": None, "prev": None}
        info = e.get("sid") and await self._info(e["sid"])
        i = e.get("i")
        if info and i is not None:
            eps = info["eps"]
            for k, d in (("next", i + 1), ("prev", i - 1)):
                if 0 <= d < len(eps):
                    x = eps[d]
                    out[k] = {"id": x["id"], "label": _label(x), "title": self._title({**x, "sid": e.get("sid")})}
        return out

    async def heal(self, sid: int):
        """New id of a series Dispatcharr deleted and made again (new id), found by the title its plays
        were logged under; None when unknown or ambiguous. Moves every saved mark of the old id (plays, Watch
        later, liked, resume) to the new one. Episode ids died too: resume rows and plays move to the new
        episode with the same season + episode number (read from the play names); rows without a match drop."""
        try:
            q = self.db.execute
            new = []
            try:  # the index build's remap knows it (dev75)
                new = q("SELECT r.new FROM vod_remap r JOIN series s ON s.id = r.new WHERE r.kind='series' AND "
                        "r.old=? AND r.new<>?", (sid, sid)).fetchall()
            except sqlite3.Error:
                pass
            title = ""
            if not new:
                r = q("SELECT name FROM plays WHERE sid=? AND name IS NOT NULL ORDER BY id DESC LIMIT 1",
                      (sid,)).fetchone()
                title = (r[0] if r else "").split(" · ")[0].strip()
                if not title:
                    return None
                new = q("SELECT id FROM series WHERE name=? COLLATE NOCASE AND id<>?", (title, sid)).fetchall()
            if len(new) != 1:
                return None
            nid = new[0][0]
            info = None
            try:
                info = await self._info(nid)
            except Exception as e:
                log.warning("heal of series %s: no episode list of %s: %s", sid, nid, e)
            byse = {(e["s"], e["n"]): e["id"] for e in info["eps"]} if info else {}
            se = {}  # old episode id -> (season, episode)
            for item, name in q("SELECT item, name FROM plays WHERE sid=? AND kind='episode'", (sid,)).fetchall():
                m = re.search(r"S(\d+)\s*E(\d+)", name or "", re.I)
                if m and str(item).isdigit():
                    se[int(item)] = (int(m.group(1)), int(m.group(2)))
            try:
                for item, s_, e_ in q("SELECT item, season, ep FROM aerio_progress WHERE sid=? AND kind='episode'",
                                      (sid,)).fetchall():
                    se.setdefault(item, (s_, e_))
            except sqlite3.Error:
                pass
            with self.db:
                for row in q("SELECT profile_id, kind, item, pos, dur, updated FROM resume WHERE sid=?", (sid,)).fetchall():
                    pid, kind, item, pos, dur, upd = row
                    q("DELETE FROM resume WHERE profile_id=? AND kind=? AND item=?", (pid, kind, item))
                    ne = byse.get(se.get(item))
                    if ne:
                        q("INSERT OR REPLACE INTO resume (profile_id, kind, item, sid, pos, dur, updated) "
                          "VALUES (?,?,?,?,?,?,?)", (pid, kind, ne, nid, pos, dur, upd))
                for old, k in se.items():
                    if byse.get(k):
                        q("UPDATE plays SET item=? WHERE sid=? AND kind='episode' AND item=?",
                          (str(byse[k]), sid, str(old)))
                q("UPDATE plays SET sid=? WHERE sid=?", (nid, sid))
                for t in ("watchlater", "liked"):
                    q(f"UPDATE OR REPLACE {t} SET id=? WHERE kind='series' AND id=?", (nid, sid))
                q("DELETE FROM vod_quality WHERE kind='series' AND id=?", (sid,))
                try:
                    q("UPDATE aerio_progress SET sid=? WHERE sid=?", (nid, sid))
                except sqlite3.Error:
                    pass
            log.info("series %s is gone: marks moved to %s (%s)", sid, nid, title)
            return nid
        except sqlite3.Error as e:
            log.warning("heal of series %s failed: %s", sid, e)
            return None

    async def _complete(self, sid, info):
        """Dispatcharr lists only part of a never-opened series at first (one season). When the index says
        the series has far more episodes than listed, force one provider fetch now (once per AUTO_GAP s per
        series, still under the forced-refresh rate limits) instead of waiting for INFO_TTL."""
        try:
            row = self.db.execute("SELECT eps FROM series WHERE id=?", (sid,)).fetchone()
        except sqlite3.Error:
            return info
        want = row[0] if row and row[0] else 0
        if not want or len(info["eps"]) >= want * 0.8:
            return info
        now = time.time()
        if now - self.auto.get(sid, 0) < AUTO_GAP:
            return info
        self.auto[sid] = now
        if len(self.auto) > 500:
            self.auto = {k: v for k, v in self.auto.items() if now - v < AUTO_GAP}
        if FORCE_ANY - (now - self.forced_any) > 0 or sid in self.bg:
            self.auto.pop(sid, None)  # not now: the next page open tries again
            return info
        self.bg_at.pop(sid, None)  # dev135: in the background (the page shows the partial list, then asks again)
        if self._bg(sid, lambda: self._fetch(sid, force=True), True):
            self.forced_any = now
        return info

    async def refresh(self, sid: int):
        """"Refresh episodes": Dispatcharr fetches the series from the provider now, the caches drop it.
        (status, details body | None, wait s). One per series per FORCE_GAP s, one per FORCE_ANY s overall;
        Dispatcharr's 429 is passed on with its Retry-After."""
        now = time.time()
        wait = max(FORCE_GAP - (now - self.forced.get(sid, 0)), FORCE_ANY - (now - self.forced_any))
        if wait > 0:
            return 429, None, int(wait) + 1
        self.forced[sid] = self.forced_any = now
        if len(self.forced) > 500:
            self.forced = {k: v for k, v in self.forced.items() if now - v < FORCE_GAP}
        try:
            info = await self._fetch(sid, force=True)
        except Exception as e:
            st = getattr(getattr(e, "response", None), "status_code", None)
            if st == 429:
                ra = e.response.headers.get("retry-after") or ""
                return 429, None, int(ra) if ra.isdigit() else FORCE_GAP
            raise
        if info is None:
            return 404, None, 0
        for k in [k for k in self.bodies if k == f"s{sid}" or k.startswith(f"s{sid}:")]:
            self.bodies.pop(k, None)
        return 200, await self.details(sid), 0

    # ---------- TMDB ----------
    @staticmethod
    def _trim_tv(d):
        cert = next((c.get("rating") for c in (d.get("content_ratings") or {}).get("results") or []
                     if c.get("iso_3166_1") == "US" and c.get("rating")), "")
        cast = []
        for c in ((d.get("aggregate_credits") or {}).get("cast") or [])[:CAST_MAX]:
            if c.get("id"):
                roles = c.get("roles") or [{}]
                cast.append({"id": c["id"], "name": c.get("name"), "role": roles[0].get("character") or "",
                             "photo": c.get("profile_path")})
        rt = d.get("episode_run_time") or []
        return {
            "title": d.get("name"), "tagline": d.get("tagline") or "", "overview": d.get("overview") or "",
            "first": d.get("first_air_date") or "", "last": d.get("last_air_date") or "",
            "status": d.get("status") or "", "runtime": rt[0] if rt else None,
            "genres": [g.get("name") for g in d.get("genres") or [] if g.get("name")],
            "vote": _num(d.get("vote_average")), "votes": d.get("vote_count") or 0,
            "pop": round(d.get("popularity") or 0, 3),
            "backdrop": d.get("backdrop_path"), "poster": d.get("poster_path"), "cert": cert or "",
            "seasons": {str(s["season_number"]): s.get("name") or "" for s in d.get("seasons") or []
                        if s.get("season_number") is not None},
            "cast": cast,
            "directors": [{"id": c["id"], "name": c.get("name")} for c in d.get("created_by") or [] if c.get("id")][:3],
            "networks": [n.get("name") for n in d.get("networks") or [] if n.get("name")][:2],
        }

    @staticmethod
    def _trim_season(d):
        return {"episodes": {str(e["episode_number"]): {
            "name": e.get("name") or "", "plot": e.get("overview") or "", "still": e.get("still_path"),
            "runtime": e.get("runtime") or None, "air": e.get("air_date") or "", "vote": _num(e.get("vote_average"))}
            for e in d.get("episodes") or [] if e.get("episode_number") is not None}}

    def _tv_begin(self, tid):
        """dev135: TMDB tv data from the cache now, else its request started (tmdb.begin); (None, None) without."""
        if not tid or not self.tmdb.on or not hasattr(self.tmdb, "begin"):
            return None, (asyncio.ensure_future(self._tv(tid)) if tid and self.tmdb.on else None)
        key = f"tmdb:tv:{tid}"
        return self.tmdb.begin(key, TV_TTL, lambda: self.tmdb._tmdb(
            key, f"/tv/{tid}", {"append_to_response": "aggregate_credits,content_ratings", "language": "en-US"},
            self._trim_tv, TV_TTL), lambda v: self._tv_note(tid, v))

    async def _tv_settle(self, tid, started, budget):
        """(tv data, late task | None): waits at most `budget` s (tmdb.settle)."""
        if started[1] is None:
            return started[0], None
        if hasattr(self.tmdb, "settle"):
            return await self.tmdb.settle(f"tmdb:tv:{tid}", started, budget)
        return await started[1], None

    def _tv_note(self, tid, t):
        if t and self.catalog:
            self.catalog.note(tid, t)  # genres/popularity for the grid: no second fetch
        ce = getattr(self, "certs", None)
        if t and ce is not None and "cert" in t:
            ce.note("series", tid, t.get("cert"))  # US age rating (kid VOD cap)

    async def _tv(self, tid):
        if not tid:
            return None
        t = await self.tmdb._tmdb(f"tmdb:tv:{tid}", f"/tv/{tid}",
                                  {"append_to_response": "aggregate_credits,content_ratings", "language": "en-US"},
                                  self._trim_tv, TV_TTL)
        if t and self.catalog:
            self.catalog.note(tid, t)  # genres/popularity for the grid: no second fetch
        ce = getattr(self, "certs", None)
        if t and ce is not None and "cert" in t:
            ce.note("series", tid, t.get("cert"))  # US age rating (kid VOD cap)
        return t

    def _hit(self, key):
        hit = self.bodies.get(key)
        return hit[1] if hit and hit[0] > time.time() else None

    def _body(self, key, obj, ttl):
        b = Body(obj)
        if len(self.bodies) > 1000:
            self.bodies.clear()
        self.bodies[key] = (time.time() + ttl, b)
        return b

    # ---------- endpoints ----------
    async def details(self, sid: int):
        """Body for the series page, or None when Dispatcharr has no such series."""
        key = f"s{sid}"
        hit = self._hit(key)
        if hit:
            return hit
        t0 = time.monotonic()
        row = self.db.execute("SELECT poster, tmdb_id FROM series WHERE id=?", (sid,)).fetchone()
        tid0 = row[1] if row and row[1] else None
        tv = self._tv_begin(tid0)  # tmdb id known from the index: Dispatcharr and TMDB at the same time
        info = await self._info(sid)
        if info is None:
            nid = await self.heal(sid)
            return await self.details(nid) if nid else None
        info = await self._complete(sid, info)
        tid = info["tmdb_id"] or tid0
        if tid and not tid0:
            tv = self._tv_begin(tid)
        t, late = await self._tv_settle(tid0 or tid, tv, TMDB_WAIT - (time.monotonic() - t0))
        t = t or {}
        names = t.get("seasons") or {}
        seasons = []
        for e in info["eps"]:
            if not seasons or seasons[-1]["n"] != e["s"]:
                seasons.append({"n": e["s"], "name": names.get(str(e["s"])) or
                                ("Specials" if e["s"] == 0 else f"Season {e['s']}"), "eps": []})
            seasons[-1]["eps"].append({k: e[k] for k in ("id", "n", "name", "plot", "air", "dur", "img")})
        y1 = _year(t.get("first")) or info["year"] or _year(info["release"])
        y2 = _year(t.get("last"))
        genres = t.get("genres") or [g.strip() for g in re.split(r"[,/]", info["genre"]) if g.strip()]
        out = {
            "id": sid, "kind": "series", "name": info["name"] or t.get("title"), "tmdb_id": tid,
            "year": y1, "year_end": y2 if y2 and y2 != y1 else None, "status": t.get("status") or "",
            "runtime": t.get("runtime"), "rating": t.get("vote") or info["rating"], "votes": t.get("votes") or 0,
            "cert": t.get("cert") or "", "genres": genres, "tagline": t.get("tagline") or "",
            "plot": t.get("overview") or info["plot"], "networks": t.get("networks") or [],
            "poster": row[0] if row else None, "poster_tmdb": t.get("poster") or info["cover"],
            "backdrop": t.get("backdrop") or info["backdrop"], "cast": t.get("cast") or [],
            "directors": t.get("directors") or [], "tmdb": bool(t),
            "categories": self.catalog.cats_of(sid) if self.catalog else [],
            "seasons": seasons, "episodes": len(info["eps"]),
        }
        if info.get("trailer"):  # dev81: trailer id Dispatcharr stores (no request)
            out["trailer"] = info["trailer"]
        disp(out, raw=True)  # display title + badge; raw for the title page's small source line
        qual = getattr(self.tmdb, "qual", None)
        if qual is not None:  # probe badges of the episode played last (per source)
            qa = qpage(qual.get("series", sid), out.get("q"))
            if qa and qa != [out.get("q")]:
                out["qa"] = qa
        # dev135: TMDB still loading (nothing cached) or a due episode refresh running: the page asks once more
        pending = (late is not None and not late.done() and not t) or bool(self.bg.get(sid))
        if pending:
            out["pending"] = True
        if late is not None and late.done():
            ttl = 0  # TMDB landed meanwhile: not kept (the next ask builds it with TMDB)
        elif pending or late is not None:
            ttl = 60
        else:
            ttl = 900 if t or not self.tmdb.on else 60
        b = self._body(key, out, ttl)
        b.pending = pending
        if late is not None and not late.done():
            late.add_done_callback(lambda _f: self._drop_body(sid))
        return b

    async def season(self, sid: int, n: int):
        """TMDB episode data of one season keyed by episode number ({} without TMDB)."""
        key = f"s{sid}:{n}"
        hit = self._hit(key)
        if hit:
            return hit
        row = self.db.execute("SELECT tmdb_id FROM series WHERE id=?", (sid,)).fetchone()
        tid = row[0] if row and row[0] else None
        if not tid:
            info = await self._info(sid)
            tid = info and info["tmdb_id"]
        s = None
        if tid:
            s = await self.tmdb._tmdb(f"tmdb:season:{tid}:{n}", f"/tv/{tid}/season/{n}", {"language": "en-US"},
                                      self._trim_season, TV_TTL)
        return self._body(key, {"n": n, "episodes": (s or {}).get("episodes") or {}, "tmdb": bool(s)},
                          3600 if s is not None or not self.tmdb.on else 60)
