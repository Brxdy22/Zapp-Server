"""Series pages: Dispatcharr series + episodes merged with TMDB tv data
(optional, TMDB_KEY), plus episode lookups for the VOD player.

Dispatcharr: /api/vod/series/<id>/provider-info/ gives the series with its
episodes grouped by season for the best M3U relation (priority order),
container extension per episode, and the relation's category. It is DB-only
when the episodes were fetched before (refresh_interval keeps it that way for
REFRESH_H hours); a series never opened in Dispatcharr is fetched from the
provider once (Dispatcharr's own UI does the same). Episodes play through
/proxy/vod/episode/<uuid>?m3u_account_id=<that relation's account>.

TMDB: /tv/<id> (aggregate cast, content rating) and /tv/<id>/season/<n>
(episode names, stills, plots, runtimes), cached 7 days.
"""
import asyncio
import logging
import re
import time

from .body import Body
from .tmdb import CAST_MAX, TV_TTL, _num, _tid, _year

log = logging.getLogger("zapp.shows")

INFO_TTL = 900  # Dispatcharr episode list kept in memory
REFRESH_H = 168  # Dispatcharr refreshes a series' episodes from the provider after this many hours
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

    # ---------- Dispatcharr ----------
    async def _info(self, sid: int):
        """Trimmed series info with episodes in play order, or None (unknown series)."""
        hit = self.infos.get(sid)
        if hit and time.time() - hit[0] < INFO_TTL:
            return hit[1]
        fut = self.inflight.get(sid)
        if fut:
            return await asyncio.shield(fut)
        fut = self.inflight[sid] = asyncio.get_running_loop().create_future()
        try:
            out = await self._fetch(sid)
            fut.set_result(out)
            return out
        except Exception as e:
            fut.set_exception(e)
            fut.exception()
            raise
        finally:
            self.inflight.pop(sid, None)

    async def _fetch(self, sid):
        r = await self.dc.get(f"/api/vod/series/{sid}/provider-info/",
                              params={"refresh_interval": REFRESH_H}, timeout=90)
        if r.status_code in (400, 404):
            return None
        r.raise_for_status()
        d = r.json()
        cp = d.get("custom_properties") or {}
        acct = (d.get("m3u_account") or {}).get("id")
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
                            "img": bool(e.get("movie_image"))})
        eps.sort(key=lambda e: (e["s"] == 0, e["s"], e["n"], e["id"]))  # specials last
        bd = cp.get("backdrop_path") or []
        out = {
            "id": sid, "name": d.get("name") or "", "plot": d.get("description") or "", "year": d.get("year"),
            "genre": d.get("genre") or "", "rating": _num(d.get("rating")), "tmdb_id": _tid(d.get("tmdb_id")),
            "account": acct, "cover": _tmdb_file((d.get("cover") or {}).get("url")),
            "backdrop": _tmdb_file(bd[0] if isinstance(bd, list) and bd else bd if isinstance(bd, str) else ""),
            "release": cp.get("releaseDate") or "", "eps": eps,
        }
        for i, e in enumerate(eps):
            self.eps[e["id"]] = {**e, "sid": sid, "sname": out["name"], "year": out["year"], "account": acct,
                                 "i": i}
        if len(self.eps) > 50000:
            self.eps.clear()
        if len(self.infos) > 500:
            self.infos.clear()
        self.infos[sid] = (time.time(), out)
        return out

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
            raise RuntimeError("episode not found")
        title = self._title(e)
        name = f"{e['sname']} · {_label(e)}" + (f" · {title}" if title else "")
        return ({"id": f"e{eid}", "uuid": e["uuid"], "name": name, "year": e.get("year"),
                 "duration_secs": e.get("dur")},
                {"account": e.get("account"), "stream_id": None, "ext": e.get("ext") or "",
                 "exts": [e["ext"]] if e.get("ext") else []})

    async def nav(self, eid: int) -> dict:
        """Series, label and next/previous episode for the player (not cached with the probe)."""
        e = await self.episode(eid)
        if e is None:
            return {}
        out = {"series": e.get("sid"), "sname": e.get("sname"), "label": _label(e), "title": self._title(e),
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

    async def _tv(self, tid):
        if not tid:
            return None
        t = await self.tmdb._tmdb(f"tmdb:tv:{tid}", f"/tv/{tid}",
                                  {"append_to_response": "aggregate_credits,content_ratings", "language": "en-US"},
                                  self._trim_tv, TV_TTL)
        if t and self.catalog:
            self.catalog.note(tid, t)  # genres/popularity for the grid: no second fetch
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
        row = self.db.execute("SELECT poster, tmdb_id FROM series WHERE id=?", (sid,)).fetchone()
        if row and row[1]:  # tmdb id known from the index: Dispatcharr and TMDB at the same time
            info, t = await asyncio.gather(self._info(sid), self._tv(row[1]))
        else:
            info, t = await self._info(sid), None
        if info is None:
            return None
        tid = info["tmdb_id"] or (row[1] if row else None)
        if tid and t is None:
            t = await self._tv(tid)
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
        return self._body(key, out, 900 if t or not self.tmdb.on else 60)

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
