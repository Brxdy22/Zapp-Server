"""Movie pages: TMDB details/cast/person (optional, TMDB_KEY) merged with
Dispatcharr data. Person pages look titles up in the local movie and series
indexes (catalog.py). Series pages live in shows.py (same cache + images).

TMDB answers are trimmed and cached in SQLite for 30 days; images go through
the backend (resized WebP, disk + memory cache, see logos.py). Without
TMDB_KEY (or a movie without tmdb_id) the pages use Dispatcharr data only.
The key never reaches logs: errors are logged by type and path only.
"""
import asyncio
import json
import logging
import os
import re
import time

import httpx

from . import db as dbm
from .body import Body
from .titles import disp
from .quality import page as qpage
from .logos import Logos
from .trailer import of_props

log = logging.getLogger("zapp.tmdb")

TTL = 30 * 86400
TV_TTL = 7 * 86400  # running shows change (new seasons / episodes)
MISS_TTL = 86400  # TMDB 404 cached this long
DMOV_TTL = 3600
# dev135: a title page waits at most this long (from its request) for a TMDB answer not in the cache; a slower one
# lands in the cache in the background (the page body says "pending" and the client asks once more)
TMDB_WAIT = 1.0
IMG_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}\.(jpg|jpeg|png)$")
# kind -> (TMDB size, box, quality, memory entries)
IMG = {
    "backdrop": ("w1280", (1280, 720), 70, 60),
    "profile": ("w185", (185, 278), 78, 600),
    "poster": ("w342", (342, 513), 78, 300),
    "still": ("w300", (300, 169), 75, 300),
    "card": ("w780", (512, 288), 72, 400),  # Catalog row tiles + hover preview (backdrop art, tile size)
}
CAST_MAX = 20
RECS_N = 40  # recommendation ids kept per title
IMG_CC = "public, max-age=2592000, immutable"  # TMDB file names are content-addressed


def _year(s):
    try:
        return int(str(s)[:4]) or None
    except (TypeError, ValueError):
        return None


def _num(x):
    try:
        return round(float(x), 1) or None
    except (TypeError, ValueError):
        return None


def _tid(x):
    s = str(x or "").strip()
    return int(s) if s.isdigit() and int(s) > 0 else None


def _quiet(f):
    """Done callback: a late background task's error is logged, never left unretrieved."""
    if not f.cancelled() and f.exception() is not None:
        log.warning("tmdb background: %s", type(f.exception()).__name__)


class Tmdb:
    def __init__(self, dc, db, data_dir):
        self.dc = dc
        self.db = db
        key = os.environ.get("TMDB_KEY", "").strip()
        self.on = bool(key)
        hdr, params = {"Accept": "application/json"}, {}
        if key.startswith("eyJ"):  # v4 read access token
            hdr["Authorization"] = f"Bearer {key}"
        elif key:
            params["api_key"] = key
        self.api = httpx.AsyncClient(base_url="https://api.themoviedb.org/3", headers=hdr, params=params,
                                     timeout=httpx.Timeout(12, connect=6))
        self.cdn = httpx.AsyncClient(base_url="https://image.tmdb.org/t/p", timeout=httpx.Timeout(20, connect=6))
        self.images = {k: Logos(None, data_dir, f"tmdb/{k}", box=v[1], quality=v[2], fetch=self._img_fetch(k),
                                ttl=TTL, mem_max=v[3]) for k, v in IMG.items()}
        self.inflight: dict[str, asyncio.Future] = {}
        self.dmov: dict[int, tuple[float, dict]] = {}
        self.dmov_bg: set = set()  # dev135: movie ids with a background refresh running
        self.bodies: dict[str, tuple[float, Body]] = {}
        self.catalog = None  # set by main (local movie index)
        self.series = None  # set by main (local series index)
        self.colls = None  # set by main (colls.Colls: the title page's collection chip)
        self.qual = None  # set by main (quality.Quality: the title page's probe badges, qa)
        self._next = 0.0  # bulk fill rate limiter (shared by both indexes): earliest next request
        self._pause = 0.0  # 429 backoff until
        if not self.on:
            log.info("TMDB_KEY not set: movie pages use Dispatcharr data only")

    async def close(self):
        await self.api.aclose()
        await self.cdn.aclose()

    # ---------- bulk fill limiter ----------
    async def slot(self, rate: float):
        while True:
            now = time.time()
            if now < self._pause:
                await asyncio.sleep(self._pause - now)
                continue
            if now >= self._next:
                self._next = now + 1 / rate
                return
            await asyncio.sleep(self._next - now)

    def backoff(self, wait: float):
        self._pause = max(self._pause, time.time() + wait)

    # ---------- TMDB JSON (SQLite cache, one request per key at a time) ----------
    def _cached(self, key, ttl=TTL):
        row = self.db.execute("SELECT value, fetched FROM cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        val = json.loads(row[0])
        if time.time() - row[1] > (MISS_TTL if val is False else ttl):
            return None
        return val

    def _stale(self, key):
        """dev135: the cached TMDB object of any age (None when none / a 404 mark): shown while a new one loads."""
        row = self.db.execute("SELECT value FROM cache WHERE key=?", (key,)).fetchone()
        val = json.loads(row[0]) if row else None
        return val or None

    def begin(self, key, ttl, fetch, after=None):
        """dev135: (value, None) from the cache now, else (None, task) with the TMDB request running. after(value)
        runs on either (index / age-rating notes). No key: (None, None)."""
        if not self.on:
            return None, None
        hit = self._cached(key, ttl)
        if hit is not None:
            if after:
                after(hit)
            return hit, None

        async def run():
            v = await fetch()
            if after:
                after(v)
            return v

        return None, asyncio.ensure_future(run())

    async def settle(self, key, started, budget):
        """dev135: (value, None) when begin()'s request answers within `budget` s; else (the stale cached object or
        None, the task) - the task keeps going and fills the cache for the next request."""
        val, task = started
        if task is None:
            return val, None
        if not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), max(budget, 0.01))
            except TimeoutError:
                task.add_done_callback(_quiet)
                return self._stale(key), task
        try:
            return task.result(), None
        except Exception as e:
            log.warning("tmdb %s: %s", key, type(e).__name__)
            return None, None

    async def _tmdb(self, key, path, params, trim, ttl=TTL):
        """Trimmed TMDB object, False when TMDB has none, None on errors/no key."""
        if not self.on:
            return None
        hit = self._cached(key, ttl)
        if hit is not None:
            return hit
        fut = self.inflight.get(key)
        if fut:
            return await asyncio.shield(fut)
        fut = self.inflight[key] = asyncio.get_running_loop().create_future()
        val = None
        try:
            r = await self.api.get(path, params=params)
            if r.status_code == 200:
                val = trim(r.json())
            elif r.status_code == 404:
                val = False
            else:
                log.warning("tmdb %s: HTTP %s", key, r.status_code)
            if val is not None:
                self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                                (key, json.dumps(val), time.time()))
                self.db.commit()
        except Exception as e:  # never str(e): it can hold the request URL
            log.warning("tmdb %s: %s", key, type(e).__name__)
        finally:
            fut.set_result(val)
            self.inflight.pop(key, None)
        return val

    # ---------- recommendations (Catalog shelves: "Because you watched") ----------
    @staticmethod
    def _recs_key(kind, tid):
        return f"tmdb:recs:{'tv' if kind == 'series' else 'movie'}:{tid}"

    @staticmethod
    def _trim_recs(d):
        return [x["id"] for x in d.get("results") or []
                if isinstance(x, dict) and isinstance(x.get("id"), int) and not isinstance(x.get("id"), bool)][:RECS_N]

    def recs_cached(self, kind, tid):
        """Cached TMDB recommendation ids (list), False when TMDB has none, None when not cached / no key."""
        if not self.on or not tid:
            return None
        return self._cached(self._recs_key(kind, tid))

    async def recs(self, kind, tid):
        """TMDB recommendation ids for a movie / series tmdb id (one call, cached 30 days, trimmed to ids)."""
        if not tid:
            return None
        tk = "tv" if kind == "series" else "movie"
        return await self._tmdb(self._recs_key(kind, tid), f"/{tk}/{tid}/recommendations",
                                {"language": "en-US", "page": 1}, self._trim_recs)

    @staticmethod
    def _trim_movie(d):
        cert = ""
        for c in (d.get("release_dates") or {}).get("results") or []:
            if c.get("iso_3166_1") == "US":
                cert = next((x.get("certification") for x in c.get("release_dates") or [] if x.get("certification")), "")
        credits = d.get("credits") or {}
        return {
            "title": d.get("title"), "tagline": d.get("tagline") or "", "overview": d.get("overview") or "",
            "runtime": d.get("runtime") or None, "release_date": d.get("release_date") or "",
            "genres": [g.get("name") for g in d.get("genres") or [] if g.get("name")],
            "vote": _num(d.get("vote_average")), "votes": d.get("vote_count") or 0,
            "pop": round(d.get("popularity") or 0, 3),
            "backdrop": d.get("backdrop_path"), "poster": d.get("poster_path"), "cert": cert or "",
            "cbackdrop": (d.get("belongs_to_collection") or {}).get("backdrop_path"),  # collection page art (dev65)
            "cast": [{"id": c["id"], "name": c.get("name"), "role": c.get("character") or "",
                      "photo": c.get("profile_path")} for c in (credits.get("cast") or [])[:CAST_MAX] if c.get("id")],
            "directors": [{"id": c["id"], "name": c.get("name")} for c in credits.get("crew") or []
                          if c.get("job") == "Director" and c.get("id")][:3],
        }

    @staticmethod
    def _credits(credits, date):
        seen, out = set(), []
        for c in (credits.get("cast") or []) + (credits.get("crew") or []):
            mid = c.get("id")
            if not mid or mid in seen:
                continue
            seen.add(mid)
            out.append({"id": mid, "role": c.get("character") or c.get("job") or "",
                        "pop": round(c.get("popularity") or 0, 2), "year": _year(c.get(date)),
                        "eps": c.get("episode_count") or 0})  # tv: guest spots after real roles
        return out

    @classmethod
    def _trim_person(cls, d):
        return {
            "name": d.get("name"), "bio": d.get("biography") or "", "photo": d.get("profile_path"),
            "birthday": d.get("birthday") or "", "deathday": d.get("deathday") or "",
            "place": d.get("place_of_birth") or "", "dept": d.get("known_for_department") or "",
            "credits": cls._credits(d.get("movie_credits") or {}, "release_date"),
            "tv": cls._credits(d.get("tv_credits") or {}, "first_air_date"),
        }

    # ---------- Dispatcharr movie ----------
    async def _dmovie(self, mid):
        """Dispatcharr's movie. dev135: an expired copy answers now while a new one loads in the background."""
        hit = self.dmov.get(mid)
        if hit:
            if time.time() - hit[0] >= DMOV_TTL and mid not in self.dmov_bg:
                self.dmov_bg.add(mid)
                asyncio.ensure_future(self._dmovie_bg(mid))
            return hit[1]
        return await self._dmovie_get(mid)

    async def _dmovie_bg(self, mid):
        try:
            m = await self._dmovie_get(mid)
            if m is None:  # gone: the next page open asks again (404 -> backstop)
                self.dmov.pop(mid, None)
                self.bodies.pop(f"d{mid}", None)
        except Exception as e:
            log.info("movie %s: background refresh failed: %s", mid, type(e).__name__)
        finally:
            self.dmov_bg.discard(mid)

    async def _dmovie_get(self, mid):
        r = await self.dc.get(f"/api/vod/movies/{mid}/")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        m = r.json()
        if len(self.dmov) > 2000:
            self.dmov.clear()
        self.dmov[mid] = (time.time(), m)
        return m

    def _body(self, key, obj, ttl):
        b = Body(obj)
        if len(self.bodies) > 1000:
            self.bodies.clear()
        self.bodies[key] = (time.time() + ttl, b)
        return b

    def drop_moved(self, mids):
        """dev77: movie ids Dispatcharr made again (remap): their cached Dispatcharr answer and page body go."""
        n = 0
        for i in mids:
            n += self.dmov.pop(i, None) is not None
            self.bodies.pop(f"d{i}", None)
        return n

    def _hit(self, key):
        hit = self.bodies.get(key)
        return hit[1] if hit and hit[0] > time.time() else None

    # ---------- endpoints ----------
    async def details(self, mid: int):
        """Body for the title page, or None when Dispatcharr has no such movie."""
        key = f"d{mid}"
        hit = self._hit(key)
        if hit:
            return hit
        t0 = time.monotonic()
        m = await self._dmovie(mid)
        if m is None:
            return None
        tid = _tid(m.get("tmdb_id"))
        t, late = None, None
        if tid:
            tk = f"tmdb:movie:{tid}"
            t, late = await self.settle(tk, self.begin(tk, TTL, lambda: self._tmdb(
                tk, f"/movie/{tid}", {"append_to_response": "credits,release_dates", "language": "en-US"},
                self._trim_movie), lambda v: self._movie_note(tid, v)), TMDB_WAIT - (time.monotonic() - t0))
            if late is not None:  # dev135: slow TMDB: this body is short-lived, the answer refreshes it
                late.add_done_callback(lambda _f, k=key: self.bodies.pop(k, None))
        t = t or {}
        dur = m.get("duration_secs")
        genres = t.get("genres") or [g.strip() for g in (m.get("genre") or "").split(",") if g.strip()]
        out = {
            "id": mid, "name": m.get("name") or t.get("title"), "tmdb_id": tid,
            "year": m.get("year") or _year(t.get("release_date")),
            "runtime": t.get("runtime") or (round(dur / 60) if dur else None),
            "rating": t.get("vote") or _num(m.get("rating")), "votes": t.get("votes") or 0,
            "cert": t.get("cert") or "", "genres": genres, "tagline": t.get("tagline") or "",
            "plot": t.get("overview") or m.get("description") or "",
            "poster": (m.get("logo") or {}).get("id"), "poster_tmdb": t.get("poster"),
            "backdrop": t.get("backdrop"), "cast": t.get("cast") or [], "directors": t.get("directors") or [],
            "tmdb": bool(t), "categories": self.catalog.cats_of(mid) if self.catalog else [],
        }
        tr = of_props(m.get("custom_properties"))  # dev81: trailer id Dispatcharr stores (no request)
        if tr:
            out["trailer"] = tr
        if self.colls is not None and tid:  # collection chip + row: local index only (one PK read)
            try:
                c = await dbm.run(self.colls.of_tmdb, tid)
            except Exception:
                c = None
            if c:
                out["coll"] = c
        disp(out, raw=True)  # display title + badge; raw for the title page's small source line
        if self.qual is not None:  # probe badges (4K / HDR / DV / 5.1): only from earlier plays
            qa = qpage(self.qual.get("movie", mid), out.get("q"))
            if qa and qa != [out.get("q")]:
                out["qa"] = qa
        if late is not None and not t:
            out["pending"] = True  # dev135: TMDB still loading: the page asks once more
        # an error/no-key answer is kept briefly so a working TMDB fills it soon
        ttl = 60 if late is not None else 3600 if t or not self.on else 60
        b = self._body(key, out, 0 if late is not None and late.done() else ttl)  # landed meanwhile: not kept
        b.pending = late is not None and not t
        return b

    def _movie_note(self, tid, t):
        if t and self.catalog:
            self.catalog.note(tid, t)  # genres/popularity for the grid: no second fetch
        ce = getattr(self, "certs", None)
        if t and ce is not None and "cert" in t:
            ce.note("movie", tid, t.get("cert"))  # US age rating (kid VOD cap)

    async def person(self, tid: int):
        """Body for the cast page, or None when TMDB has nobody under tid."""
        if not self.on:
            return Body({"id": tid, "error": "no TMDB_KEY", "items": []})
        ready = await self.catalog.wait_ready(2)  # still building: page polls (ready=false)
        ready = await self.series.wait_ready(0.5) and ready
        key = f"p{tid}"
        hit = self._hit(key)
        if hit and ready:
            return hit
        # person2: with tv_credits (older person entries had movies only)
        p = await self._tmdb(f"tmdb:person2:{tid}", f"/person/{tid}",
                             {"append_to_response": "movie_credits,tv_credits", "language": "en-US"}, self._trim_person)
        if p is False or (p is None and self.on):
            return None if p is False else Body({"id": tid, "error": "tmdb unavailable", "items": []})

        def match(cat, credits):
            items, seen = [], set()
            if cat.ready:
                rows = cat.by_tmdb(c["id"] for c in credits)  # duplicates: first one
                for c in sorted(credits, key=lambda c: (-c.get("eps", 0), -c["pop"])):
                    row = rows.get(c["id"])
                    if row and row[0] not in seen:
                        seen.add(row[0])
                        items.append(disp({"id": row[0], "name": row[1], "year": row[2] or c["year"],
                                           "poster": row[3], "rating": row[4], "role": c["role"]}))
            return items

        out = {"id": tid, **{k: p[k] for k in ("name", "bio", "photo", "birthday", "deathday", "place", "dept")},
               "credits": len(p["credits"]), "items": match(self.catalog, p["credits"]),
               "tv_credits": len(p.get("tv") or ()), "series": match(self.series, p.get("tv") or []), "ready": ready}
        b = Body(out)
        if ready:
            self.bodies[key] = (time.time() + 3600, b)
        return b

    # ---------- images ----------
    def _img_fetch(self, kind):
        size = IMG[kind][0]

        async def fetch(name):
            try:
                r = await self.cdn.get(f"/{size}/{name}")
            except httpx.HTTPError as e:
                log.info("tmdb image %s: %s", kind, type(e).__name__)
                return 502, b"", ""
            return r.status_code, r.content, r.headers.get("content-type", "image/jpeg")

        return fetch

    async def image(self, kind, name):
        if kind not in self.images or not IMG_RE.match(name):
            return None
        return await self.images[kind].get(name)
