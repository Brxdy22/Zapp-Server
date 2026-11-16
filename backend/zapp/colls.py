"""TMDB collections in the library (dev44): title page "Collection: X" chip + "In this collection" row, and the
collection page (#/collection/<key>). GET /api/vod/collection?key=<slug>&name=<raw name>.

Data: the `collections` table (themes.coll_rows, rebuilt by the theme sync; never per request) and the
tmdb_text (kind, coll) index. No TMDB call here. The table is read whole into a small in-memory index (~1k rows)
once per rebuild (themes.coll_gen). A collection is found by its key, else by its raw name (a slug clash can give
a name a new key on a later rebuild: links that carry both still open). Parts = every library movie of the
collection (first row per TMDB id: provider copies left out), by year; cards shared by all profiles (LRU,
stamp: coll_gen + movie index gen). Per profile: parts it finished carry w=1 (any provider copy finished; same
rule as the card check mark), page Body cached per (key, profile) until the marks change."""
import asyncio
import json
import logging
import re

from . import db as dbm
from .body import Body, Lru
from .profiles import DEFAULT

log = logging.getLogger("zapp.colls")

KEEP = 200  # collections' part lists kept
BODIES = 400  # page bodies kept (collection x profile)
PART_MAX = 100  # parts listed per collection (TMDB's biggest ones have ~60)
CARD_KEYS = ("kind", "id", "name", "year", "rating", "poster", "backdrop", "genres", "tag")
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
        done = await self._finished(pid)
        w = tuple(i for i, ids in enumerate(idl) if any(x in done for x in ids))
        bk = (ck, pid)
        hit = self.bodies.get(bk)
        if hit and hit[0] == (stamp, w):
            return hit[1]
        ws = set(w)
        parts = [{**p, "w": 1} if i in ws else p for i, p in enumerate(cards)]
        b = Body({"key": ck, "name": c[1], "title": title_of(c[1]), "n": len(parts), "y0": c[3], "y1": c[4],
                  "art": art, "parts": parts})
        self.bodies.put(bk, ((stamp, w), b))
        return b
