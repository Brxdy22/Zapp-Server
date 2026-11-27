"""TMDB collections in the library (dev44): title page "Collection: X" chip + "In this collection" row, and the
collection page (#/collection/<key>). GET /api/vod/collection?key=<slug>&name=<raw name>.

Data: the `collections` table (themes.coll_rows, rebuilt by the theme sync; never per request) and the
tmdb_text (kind, coll) index. One TMDB call at most per collection (dev65 header art, background, _fetch_art). The table is read whole into a small in-memory index (~1k rows)
once per rebuild (themes.coll_gen). A collection is found by its key, else by its raw name (a slug clash can give
a name a new key on a later rebuild: links that carry both still open). Parts = every library movie of the
collection (first row per TMDB id: provider copies left out), by year; cards shared by all profiles (LRU,
stamp: coll_gen + movie index gen). Per profile: parts it finished carry w=1 (any provider copy finished; same
rule as the card check mark), page Body cached per (key, profile) until the marks change.

Collections shelf (dev45, GET /api/vod/shelf?id=collections, Dashboard Catalog row `collections`): one tile per
collection (display name over the art of its most popular part: cached backdrop, else poster), collections with
a part this profile watched lately (Shelves seeds' seen set: watched or in progress) first, then by pop; SHELF_CAP
tiles, SHELF_PAGE per page. The pop-ordered rows (+ tiles of the first SHELF_CAP) are built once per stamp
(coll_gen + movie index gen) on the read pool; per profile only the lately set (one PK-joined query, re-read when
the seen set changes) and the page Bodies. No TMDB call."""
import asyncio
import json
import logging
import re
from urllib.parse import quote

from . import db as dbm
from .body import Body, Lru
from .playback import _img
from .profiles import DEFAULT

log = logging.getLogger("zapp.colls")

KEEP = 200  # collections' part lists kept
BODIES = 400  # page bodies kept (collection x profile)
PART_MAX = 100  # parts listed per collection (TMDB's biggest ones have ~60)
CARD_KEYS = ("kind", "id", "name", "year", "rating", "poster", "backdrop", "genres", "tag")
SHELF_PAGE = 20  # tiles per shelf page
SHELF_CAP = 40  # tiles per shelf row (TV RAM: art per tile)
SHELF_BODIES = 64  # shelf page bodies kept (profile x page)
_SUFFIX = re.compile(r"\s*\bcollection\s*$", re.I)


def title_of(name: str) -> str:
    """Display name: the raw TMDB name minus a trailing " Collection" ("Star Wars Collection" -> "Star Wars")."""
    t = _SUFFIX.sub("", name or "").strip(" -:")
    return t or (name or "")


class Colls:
    def __init__(self, state):
        self.s = state  # app.state: catalog, themes, playback
        self.idx = (None, {}, {}, {})  # (coll_gen, by key, by raw name, by folded name): collections rows
        self.parts = Lru(KEEP)  # key -> (stamp, cards, [ids per card], art backdrop)
        self.bodies = Lru(BODIES)  # (key, pid) -> ((stamp, watched), Body)
        self.building = {}  # (key, stamp) -> future: one cold build however many askers
        self.done = {}  # pid -> (marks json the set came from, frozenset of finished movie ids)
        self.shelf_base = None  # (stamp, rows (key, name, n, art) by pop, {key: tile}, raw names listed)
        self.lately = {}  # pid -> (stamp, seen set, frozenset of collection raw names with a part seen)
        self.shelf_bodies = Lru(SHELF_BODIES)  # (pid, page) -> ((stamp, lately names), Body)
        self.arts = {}  # key -> header art URL (None: tried, TMDB had none) for parts with no cached backdrop
        self.art_jobs = {}  # key -> task: one TMDB fetch per collection however many askers

    def _gen(self):
        return getattr(getattr(self.s, "themes", None), "coll_gen", 0)

    # ---------- index (any thread; ~1k rows, once per rebuild) ----------
    def _index(self):
        g = self._gen()
        if self.idx[0] == g:
            return self.idx
        try:
            rows = dbm.reader(self.s.catalog.db).execute("SELECT key, name, n, y0, y1, art FROM collections").fetchall()
        except Exception:  # table not there yet (older DB before the v6 migration ran)
            rows = []
        self.idx = (g, {r[0]: r for r in rows}, {r[1]: r for r in rows}, {r[1].casefold(): r for r in rows})
        return self.idx

    def find(self, key="", name=""):
        """collections row (key, name, n, y0, y1, art) by key, else by raw name (exact, then casefolded), or None."""
        _, bk, bn, bf = self._index()
        return bk.get(key or "") or bn.get(name or "") or (bf.get(name.casefold()) if name else None)

    def of_tmdb(self, tid):
        """{key, name, title, n} of the collection a movie (TMDB id) belongs to, or None. One PK read + the
        in-memory index (read pool or loop; < 1 ms)."""
        if not tid:
            return None
        try:
            r = dbm.reader(self.s.catalog.db).execute(
                "SELECT coll FROM tmdb_text WHERE kind = 'movie' AND tmdb_id = ? AND ok = 1", (tid,)).fetchone()
        except Exception:
            return None
        c = self.find(name=r[0]) if r and r[0] else None
        return {"key": c[0], "name": c[1], "title": title_of(c[1]), "n": c[2]} if c else None

    # ---------- parts (read pool) ----------
    def _build(self, name, art_tid):
        """(cards by year, [movie ids per card], art backdrop): the library movies of one collection."""
        cat = self.s.catalog
        rd = dbm.reader(cat.db)
        q = (f"SELECT {cat._ccols()} FROM {cat.k.table} WHERE tmdb_id IN (SELECT tmdb_id FROM tmdb_text{{}} "
             "WHERE kind = 'movie' AND coll = ? AND ok = 1) ORDER BY id")
        try:  # without ANALYZE stats SQLite walks the (kind, tmdb_id) primary key: ~30 ms on 29k rows vs 0.1 ms
            rows = rd.execute(q.format(" INDEXED BY tmdb_text_coll"), (name,)).fetchall()
        except Exception:  # index missing (pre-v6 file): plain plan
            rows = rd.execute(q.format(""), (name,)).fetchall()
        first, ids = {}, {}
        for r in rows:  # first row per TMDB id (provider copies), every id kept for the watched check
            first.setdefault(r[5], r)
            ids.setdefault(r[5], []).append(r[0])
        keep = sorted(first.values(), key=lambda r: (r[2] is None, r[2] or 0, (r[1] or "").casefold(), r[0]))
        keep = keep[:PART_MAX]
        cards, idl, art = [], [], None
        for r, c in zip(keep, cat.cards(keep)):
            out = {k: c.get(k) for k in CARD_KEYS}
            if c.get("q"):
                out["q"] = c["q"]
            if c.get("qs"):
                out["qs"] = c["qs"]
            for k in ("sb", "nw"):  # dev93 tile badges
                if c.get(k):
                    out[k] = 1
            out["tmdb"] = r[5]
            cards.append(out)
            idl.append(tuple(ids[r[5]]))
            if r[5] == art_tid:
                art = c.get("backdrop")
        if art is None:
            art = next((c["backdrop"] for c in cards if c.get("backdrop")), None)
        return cards, idl, art

    async def _finished(self, pid):
        """Finished movie ids of profile pid (playback.watch_marks, cached there until a progress change)."""
        pb = getattr(self.s, "playback", None)
        if pb is None:
            return frozenset()
        m = pb.marks_memo.get(pid)
        if m is None:
            m = await asyncio.to_thread(pb.watch_marks, pid)
        raw = m["movie"]
        hit = self.done.get(pid)
        if hit and hit[0] is raw:
            return hit[1]
        ids = frozenset(int(k) for k, v in json.loads(raw).items() if v == 1 and str(k).isdigit())
        self.done[pid] = (raw, ids)
        return ids

    async def body(self, key="", name="", pid=DEFAULT):
        """Body {key, name, title, n, y0, y1, art, parts: [card + tmdb (+ w: finished by this profile)]}, or None
        for an unknown collection. Cached: answers on the loop once built."""
        if self.idx[0] != self._gen():
            await dbm.run(self._index)
        c = self.find(key, name)
        if c is None:
            return None
        ck = c[0]
        stamp = (self.idx[0], self.s.catalog.gen)
        got = self.parts.get(ck)
        if not got or got[0] != stamp:
            fk = (ck, stamp)
            f = self.building.get(fk)
            if f is None:
                f = self.building[fk] = asyncio.ensure_future(dbm.run(self._build, c[1], c[5]))
                f.add_done_callback(lambda _f, fk=fk: self.building.pop(fk, None))
            got = self.parts.put(ck, (stamp, *await asyncio.shield(f)))
        _, cards, idl, art = got
        later = False
        if art is None:  # no part has a cached backdrop: the art part's TMDB page, fetched once in the background
            art = self.arts.get(ck)
            if art is None and ck not in self.arts:
                later = self._fetch_art(ck, c[5])
        done = await self._finished(pid)
        w = tuple(i for i, ids in enumerate(idl) if any(x in done for x in ids))
        bk = (ck, pid)
        hit = self.bodies.get(bk)
        if hit and hit[0] == (stamp, w, art, later):
            return hit[1]
        ws = set(w)
        parts = [{**p, "w": 1} if i in ws else p for i, p in enumerate(cards)]
        d = {"key": ck, "name": c[1], "title": title_of(c[1]), "n": len(parts), "y0": c[3], "y1": c[4],
             "art": art, "parts": parts}
        if later:
            d["later"] = True  # art on its way: the page asks again shortly
        b = Body(d)
        self.bodies.put(bk, ((stamp, w, art, later), b))
        return b

    def _fetch_art(self, ck, tid) -> bool:
        """Header art for a collection whose parts have no cached backdrop (dev65; most of them: TMDB pages are
        cached only for titles someone opened). One background TMDB /movie call for the art part (the same cache
        row the title page uses, so that page is warm too): the collection's own backdrop, else the movie's.
        True while a fetch runs (the answer says "later"); never blocks the page."""
        tm = getattr(self.s, "tmdb", None)
        if tm is None or not getattr(tm, "on", False) or not tid:
            self.arts[ck] = None
            return False
        if ck in self.art_jobs:
            return True

        async def run():
            try:
                t = await tm._tmdb(f"tmdb:movie:{tid}", f"/movie/{tid}",
                                   {"append_to_response": "credits,release_dates", "language": "en-US"},
                                   tm._trim_movie)
                t = t if isinstance(t, dict) else {}
                if len(self.arts) > 4000:
                    self.arts.clear()
                self.arts[ck] = _img("backdrop", t.get("cbackdrop") or t.get("backdrop"))
            except Exception as e:  # never str(e)
                log.warning("collection art %s: %s", ck, type(e).__name__)
                self.arts[ck] = None
            finally:
                self.art_jobs.pop(ck, None)

        self.art_jobs[ck] = asyncio.ensure_future(run())
        return True

    # ---------- Collections shelf (Dashboard Catalog row) ----------
    def _tiles(self, rows):
        """{key: tile} for collections rows (key, name, n, art): display name over the art of the most popular part
        (first library row of that TMDB id; cards() art: cached backdrop, else the poster). Read pool."""
        cat = self.s.catalog
        arts = list(dict.fromkeys(r[3] for r in rows if r[3]))
        by = {}
        for i in range(0, len(arts), 500):
            part = arts[i:i + 500]
            got = dbm.reader(cat.db).execute(
                f"SELECT {cat._ccols()} FROM {cat.k.table} WHERE tmdb_id IN ({','.join('?' * len(part))}) "
                "ORDER BY id", part).fetchall()
            first = {}
            for r in got:
                first.setdefault(r[5], r)
            keep = list(first.values())
            by.update((r[5], c) for r, c in zip(keep, cat.cards(keep)))
        out = {}
        for key, name, n, art in rows:
            c = by.get(art) or {}
            out[key] = {"kind": "collection", "id": key, "key": f"coll:{key}", "name": title_of(name), "coll": name,
                        "n": n, "href": f"#/collection/{quote(key, safe='')}?n={quote(name, safe='')}",
                        "poster": c.get("poster"), "backdrop": c.get("backdrop")}
        return out

    def _shelf_build(self):
        """(rows by pop, tiles of the first SHELF_CAP). ~1k rows (no index needed), one tmdb_id IN query."""
        try:
            rows = dbm.reader(self.s.catalog.db).execute(
                "SELECT key, name, n, art FROM collections ORDER BY pop DESC, key").fetchall()
        except Exception:  # pre-v6 file
            rows = []
        return rows, self._tiles(rows[:SHELF_CAP])

    def _lately(self, ids):
        """Raw names of the collections the movie ids belong to (movies rowid + tmdb_text PK per id). Read pool."""
        if not ids:
            return frozenset()
        rd = dbm.reader(self.s.catalog.db)
        got = rd.execute(  # CROSS JOIN: movies (rowid) outer, else the planner walks tmdb_text_coll (~140 ms vs 0.4)
            "SELECT DISTINCT x.coll FROM movies m CROSS JOIN tmdb_text x ON x.kind = 'movie' AND x.tmdb_id = m.tmdb_id "
            "AND x.ok = 1 WHERE m.id IN (SELECT value FROM json_each(?)) AND x.coll IS NOT NULL AND x.coll <> ''",
            (json.dumps(sorted(ids)),)).fetchall()
        return frozenset(r[0] for r in got)

    async def shelf(self, page=0, pid=DEFAULT, seen=frozenset()):
        """Body {items: tiles, page, more, seed: None} of the Collections shelf for profile pid. seen: the profile's
        watched / in-progress (kind, id) set (Shelves._seeds). Cached: answers on the loop once built."""
        if self.idx[0] != self._gen():
            await dbm.run(self._index)
        stamp = (self.idx[0], self.s.catalog.gen)
        base = self.shelf_base
        if base is None or base[0] != stamp:
            fk = ("shelf", stamp)
            f = self.building.get(fk)
            if f is None:
                f = self.building[fk] = asyncio.ensure_future(dbm.run(self._shelf_build))
                f.add_done_callback(lambda _f, fk=fk: self.building.pop(fk, None))
            rows, tiles = await asyncio.shield(f)
            base = self.shelf_base
            if base is None or base[0] != stamp:
                base = self.shelf_base = (stamp, rows, dict(tiles), frozenset(r[1] for r in rows))
        _, rows, tiles, listed = base
        ids = frozenset(i for k, i in seen if k == "movie")
        hit = self.lately.get(pid)
        if hit and hit[0] == stamp and hit[1] == ids:
            names = hit[2]
        else:
            names = (await dbm.run(self._lately, ids)) & listed  # only listed ones change the order
            self.lately[pid] = (stamp, ids, names)
        bk = (pid, page)
        h = self.shelf_bodies.get(bk)
        if h and h[0] == (stamp, names):
            return h[1]
        order = [r for r in rows if r[1] in names] + [r for r in rows if r[1] not in names] if names else rows
        order = order[:SHELF_CAP]
        part = order[page * SHELF_PAGE:(page + 1) * SHELF_PAGE]
        miss = [r for r in part if r[0] not in tiles]
        if miss:  # a lately collection beyond the pop top: its tile once per stamp
            tiles.update(await dbm.run(self._tiles, miss))
        b = Body({"items": [tiles[r[0]] for r in part], "page": page,
                  "more": (page + 1) * SHELF_PAGE < len(order), "seed": None})
        self.shelf_bodies.put(bk, ((stamp, names), b))
        return b
