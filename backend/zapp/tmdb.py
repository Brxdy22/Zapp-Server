"""Movie pages: TMDB details/cast/person (optional, TMDB_KEY) merged with
Dispatcharr data, plus a tmdb_id -> catalogue index for person pages.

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

from .body import Body
from .logos import Logos

log = logging.getLogger("zapp.tmdb")

TTL = 30 * 86400
MISS_TTL = 86400  # TMDB 404 cached this long
IDX_TTL = 86400  # catalogue index rebuilt daily (in the background)
DMOV_TTL = 3600
IMG_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}\.(jpg|jpeg|png)$")
# kind -> (TMDB size, box, quality, memory entries)
IMG = {
    "backdrop": ("w1280", (1280, 720), 70, 60),
    "profile": ("w185", (185, 278), 78, 600),
    "poster": ("w342", (342, 513), 78, 300),
}
CAST_MAX = 20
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
        self.bodies: dict[str, tuple[float, Body]] = {}
        self.idx = None  # tmdb id (str) -> [[movie id, name, year, poster, rating], ...]
        self.idx_at = 0.0
        self.idx_task = None
        self.idx_fail = 0.0  # last failed build: retry after 60 s
        if not self.on:
            log.info("TMDB_KEY not set: movie pages use Dispatcharr data only")

    async def close(self):
        if self.idx_task:
            self.idx_task.cancel()
        await self.api.aclose()
        await self.cdn.aclose()

    # ---------- TMDB JSON (SQLite cache, one request per key at a time) ----------
    def _cached(self, key):
        row = self.db.execute("SELECT value, fetched FROM cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        val = json.loads(row[0])
        if time.time() - row[1] > (MISS_TTL if val is False else TTL):
            return None
        return val

    async def _tmdb(self, key, path, params, trim):
        """Trimmed TMDB object, False when TMDB has none, None on errors/no key."""
        if not self.on:
            return None
        hit = self._cached(key)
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
            "backdrop": d.get("backdrop_path"), "poster": d.get("poster_path"), "cert": cert or "",
            "cast": [{"id": c["id"], "name": c.get("name"), "role": c.get("character") or "",
                      "photo": c.get("profile_path")} for c in (credits.get("cast") or [])[:CAST_MAX] if c.get("id")],
            "directors": [{"id": c["id"], "name": c.get("name")} for c in credits.get("crew") or []
                          if c.get("job") == "Director" and c.get("id")][:3],
        }

    @staticmethod
    def _trim_person(d):
        credits = d.get("movie_credits") or {}
        seen, out = set(), []
        for c in (credits.get("cast") or []) + (credits.get("crew") or []):
            mid = c.get("id")
            if not mid or mid in seen:
                continue
            seen.add(mid)
            out.append({"id": mid, "role": c.get("character") or c.get("job") or "",
                        "pop": round(c.get("popularity") or 0, 2), "year": _year(c.get("release_date"))})
        return {
            "name": d.get("name"), "bio": d.get("biography") or "", "photo": d.get("profile_path"),
            "birthday": d.get("birthday") or "", "deathday": d.get("deathday") or "",
            "place": d.get("place_of_birth") or "", "dept": d.get("known_for_department") or "",
            "credits": out,
        }

    # ---------- Dispatcharr movie ----------
    async def _dmovie(self, mid):
        hit = self.dmov.get(mid)
        if hit and time.time() - hit[0] < DMOV_TTL:
            return hit[1]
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

    def _hit(self, key):
        hit = self.bodies.get(key)
        return hit[1] if hit and hit[0] > time.time() else None

    # ---------- endpoints ----------
    async def details(self, mid: int):
        """Body for the title page, or None when Dispatcharr has no such movie."""
        if self.on:
            self.ensure_index()  # warm the person-page index while the user reads
        key = f"d{mid}"
        hit = self._hit(key)
        if hit:
            return hit
        m = await self._dmovie(mid)
        if m is None:
            return None
        tid = _tid(m.get("tmdb_id"))
        t = None
        if tid:
            t = await self._tmdb(f"tmdb:movie:{tid}", f"/movie/{tid}",
                                 {"append_to_response": "credits,release_dates", "language": "en-US"}, self._trim_movie)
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
            "tmdb": bool(t),
        }
        # an error/no-key answer is kept briefly so a working TMDB fills it soon
        return self._body(key, out, 3600 if t or not self.on else 60)

    async def person(self, tid: int):
        """Body for the cast page, or None when TMDB has nobody under tid."""
        if not self.on:
            return Body({"id": tid, "error": "no TMDB_KEY", "items": []})
        idx = await self.index(wait=2)  # still building: page polls (ready=false)
        key = f"p{tid}"
        hit = self._hit(key)
        if hit and idx is not None:
            return hit
        p = await self._tmdb(f"tmdb:person:{tid}", f"/person/{tid}",
                             {"append_to_response": "movie_credits", "language": "en-US"}, self._trim_person)
        if p is False or (p is None and self.on):
            return None if p is False else Body({"id": tid, "error": "tmdb unavailable", "items": []})
        items, seen = [], set()
        if idx is not None:
            for c in sorted(p["credits"], key=lambda c: -c["pop"]):
                for row in idx.get(str(c["id"]), ())[:1]:  # duplicates in the catalogue: first one
                    if row[0] in seen:
                        continue
                    seen.add(row[0])
                    items.append({"id": row[0], "name": row[1], "year": row[2] or c["year"], "poster": row[3],
                                  "rating": row[4], "role": c["role"]})
        out = {"id": tid, **{k: p[k] for k in ("name", "bio", "photo", "birthday", "deathday", "place", "dept")},
               "credits": len(p["credits"]), "items": items, "ready": idx is not None}
        b = Body(out)
        if idx is not None:
            self.bodies[key] = (time.time() + 3600, b)
        return b

    # ---------- catalogue index ----------
    def ensure_index(self):
        if self.idx is None:
            row = self.db.execute("SELECT value, fetched FROM cache WHERE key='vodindex'").fetchone()
            if row:
                try:
                    self.idx, self.idx_at = json.loads(row[0]), row[1]
                except ValueError:
                    pass
        stale = self.idx is None or time.time() - self.idx_at > IDX_TTL
        if stale and (self.idx_task is None or self.idx_task.done()) and time.time() - self.idx_fail > 60:
            self.idx_task = asyncio.create_task(self._build())
        return self.idx

    async def index(self, wait: float = 0):
        idx = self.ensure_index()
        if idx is None and wait and self.idx_task:
            await asyncio.wait({self.idx_task}, timeout=wait)
        return self.idx

    async def _build(self):
        """Pages through Dispatcharr's movie list (DB only, no provider
        traffic), 4 pages at a time."""
        t0 = time.time()
        idx: dict[str, list] = {}
        try:
            async def fetch(n):
                for attempt in range(3):
                    r = await self.dc.get("/api/vod/movies/", params={"page": n, "page_size": 100, "ordering": "id"})
                    if r.status_code == 404:
                        return {}
                    if r.status_code == 200:
                        return r.json()
                    await asyncio.sleep(1 + attempt)
                r.raise_for_status()

            first = await fetch(1)
            pages = -(-int(first.get("count") or 0) // 100)
            page = lambda n: asyncio.sleep(0, first) if n == 1 else fetch(n)

            for i in range(1, pages + 1, 4):
                for d in await asyncio.gather(*(page(n) for n in range(i, min(i + 4, pages + 1)))):
                    for m in (d or {}).get("results") or []:
                        tid = _tid(m.get("tmdb_id"))
                        if tid:
                            idx.setdefault(str(tid), []).append(
                                [m["id"], m.get("name"), m.get("year"), (m.get("logo") or {}).get("id"), _num(m.get("rating"))])
            self.idx, self.idx_at = idx, time.time()
            self.bodies = {k: v for k, v in self.bodies.items() if not k.startswith("p")}
            self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES ('vodindex', ?, ?)",
                            (json.dumps(idx, separators=(",", ":")), self.idx_at))
            self.db.commit()
            log.info("catalogue index: %d tmdb ids from %d pages in %.1f s", len(idx), pages, time.time() - t0)
        except Exception as e:
            self.idx_fail = time.time()
            log.warning("catalogue index build failed: %s (retry in 60 s)", type(e).__name__)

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
