"""Theme search: match movies and series by what they are about, not only by their title.

Data: tmdb_text holds, per TMDB id, the text TMDB gives beyond genres (alternative titles, keywords, top cast +
directors / creators, collection, plot + tagline). A slow background fill (one /movie|tv/<id> call with
keywords, credits and alternative titles appended, popular titles first) shares the TMDB rate limiter with the
genre fill (catalog.py) and waits while that one runs. It is resumable (a row per id, kept for good) and never
blocks a request. Titles without TMDB text are still indexed by title, genres and year.

Index: one FTS5 table per kind (movies_fts, series_fts; rowid = title id, contentless) with weighted columns
(bm25: title > alt titles, collection > keywords > people > genres > year/decade > plot) and people_fts (cast and
crew of the library, rowid = TMDB person id). Sync is a diff: each doc's CRC sits in search_sig, so a sync after
a catalog rebuild or a fill batch rewrites only changed rows, in small transactions on its own connection, off
the event loop. No migration: these are caches that the module (re)creates; an older image ignores them.

Query (plan()): folded like the title index (accents, case); words and known phrases are expanded with the
curated themes.json map (christmas -> xmas, santa claus, holiday, ...; scary -> horror, ...). Two FTS queries
score each title: the words as typed (plurals included) at full weight and the expanded, prefix (as you type)
query at a lower weight; the expanded one decides membership (with the old title LIKE). A query that matches
(almost) nothing gets one typo pass: unknown words are swapped for close terms of the index vocabulary.
"""
import asyncio
import itertools
import json
import logging
import math
import re
import sqlite3
import threading
import time
import zlib
from pathlib import Path

from . import db as dbm
from .body import Lru
from .playback import _img
from .search import APOS, fold, fold_fts, fold_split, qforms
from .trend import Trend

log = logging.getLogger("zapp.themes")

COLS = ("title", "alt", "coll", "kw", "people", "genres", "meta", "plot")
WEIGHTS = (10.0, 6.0, 6.0, 5.0, 4.0, 3.0, 2.0, 1.0)
FTS = "fts5({cols}, content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 2', prefix='2 3')"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS tmdb_text (
  kind TEXT NOT NULL, tmdb_id INTEGER NOT NULL, ok INTEGER, fetched REAL,
  alt TEXT, keywords TEXT, people TEXT, coll TEXT, plot TEXT, coll_id INTEGER,
  PRIMARY KEY (kind, tmdb_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS tmdb_text_coll ON tmdb_text (kind, coll);
CREATE TABLE IF NOT EXISTS collections (key TEXT PRIMARY KEY, name TEXT, n INTEGER, y0 INTEGER, y1 INTEGER,
  art INTEGER, pop REAL, coll_id INTEGER);
CREATE VIRTUAL TABLE IF NOT EXISTS movies_fts USING {FTS.format(cols=', '.join(COLS))};
CREATE VIRTUAL TABLE IF NOT EXISTS series_fts USING {FTS.format(cols=', '.join(COLS))};
CREATE VIRTUAL TABLE IF NOT EXISTS movies_fts_v USING fts5vocab(movies_fts, 'col');
CREATE VIRTUAL TABLE IF NOT EXISTS series_fts_v USING fts5vocab(series_fts, 'col');
CREATE VIRTUAL TABLE IF NOT EXISTS people_fts USING fts5(name, n UNINDEXED, photo UNINDEXED, dept UNINDEXED,
  tokenize='unicode61 remove_diacritics 2', prefix='2 3');
CREATE TABLE IF NOT EXISTS search_sig (k INTEGER NOT NULL, id INTEGER NOT NULL, sig INTEGER,
  PRIMARY KEY (k, id)) WITHOUT ROWID;
"""
# search_sig.k: 0 movies_fts, 1 series_fts, 2 people_fts
SIG_K = {"movie": 0, "series": 1}
FTS_T = {"movie": "movies_fts", "series": "series_fts"}
TK = {"movie": "movie", "series": "tv"}  # tmdb_text.kind (TMDB namespace)

COLL_MIN = 2  # library titles (distinct TMDB ids) a TMDB collection needs to be listed in `collections`
TEXT_RATE = 8  # TMDB requests/s for the text fill (genre fill: 15)
TEXT_RATE_BUSY = 2  # while something plays
TEXT_BATCH = 40
TEXT_RETRY = 86400  # failed (non-404) ids retried after a day
SYNC_EVERY = 300  # during the fill: index sync at most this often
SYNC_DELAY = 30  # after a catalog bump
WRITE_BATCH = 400  # FTS rows per write transaction
CAST_N = 8
ALT_N = 6
KW_N = 40
PLOT_MAX = 1200
POOL = 600  # FTS matches read per query for the typo check

STOP = frozenset("movie movies film films show shows series tv about with featuring starring set in on of the a an "
                 "and or for to from like".split())
SYN_PATH = Path(__file__).with_name("themes.json")
_syn = None
_syn_lock = threading.Lock()


def synonyms() -> dict:
    """themes.json, folded: {'christmas': ('xmas', 'santa claus', ...)}. Loaded once."""
    global _syn
    if _syn is None:
        with _syn_lock:
            if _syn is None:
                try:
                    raw = json.loads(SYN_PATH.read_text(encoding="utf-8"))
                except (OSError, ValueError) as e:
                    log.warning("themes.json: %s", type(e).__name__)
                    raw = {}
                out = {}
                for k, v in raw.items():
                    fk = fold(k)
                    if k.startswith("_") or not fk or not isinstance(v, list):
                        continue
                    terms = [fold(x) for x in v if isinstance(x, str)]
                    out[fk] = tuple(dict.fromkeys(t for t in terms if t and t != fk))
                _syn = out
    return _syn


def _q(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _ptok(t: str) -> str:
    """people_fts prefix term of one folded word; 'obrien' also as the phrase 'o brien'* (raw "O'Brien")."""
    if len(t) >= 4 and t[0] in "odl" and t[1].isalpha():
        return f'({_q(t)}* OR "{t[0]} {t[1:]}"*)'
    return _q(t) + "*"


def _forms(tok: str):
    """A typed word and its simple plural/singular forms (no stemmer: it breaks as-you-type prefixes)."""
    out = [tok]
    if not tok.isdigit():
        out.append(tok + "s")
        if tok.endswith("es") and len(tok) > 4:
            out.append(tok[:-2])
        if tok.endswith("s") and len(tok) > 3:
            out.append(tok[:-1])
    return list(dict.fromkeys(out))


def _segments(toks, syn):
    """Greedy longest phrase (3, 2, 1 words) that is a themes.json key; others stay single words."""
    out, i = [], 0
    while i < len(toks):
        for n in (3, 2, 1):
            ph = " ".join(toks[i:i + n])
            if len(toks) - i >= n and (n == 1 or ph in syn):
                out.append(ph)
                i += n
                break
    return out


class Plan:
    """One query's FTS expressions: exact (words as typed, full weight) and wide (expanded + prefix: membership)."""
    __slots__ = ("fq", "exact", "wide", "terms", "fixed", "forms")

    def __init__(self, fq, exact, wide, terms, fixed=(), forms=None):
        self.fq, self.exact, self.wide, self.terms, self.fixed = fq, exact, wide, terms, fixed
        self.forms = forms or (fq,)  # search.qforms: fq + its apostrophe variants (title LIKE / tiers on each)


def plan(q: str, expand=True, prefix=True, fix=None):
    """Plan for query q (None: nothing searchable). fix: {word: [close vocabulary terms]} from the typo pass.
    terms: every folded word/phrase that may have matched (for the 'why' chip). A query with apostrophe variants
    (search.qforms: "don't" -> dont / don t) ORs one expression per form."""
    forms = qforms(q)
    if not forms:
        return None
    parts = [_plan1(f, expand, prefix, fix) for f in forms]
    if len(parts) == 1:
        exact, wide, terms = parts[0]
    else:
        exact = " OR ".join(f"({x[0]})" for x in parts)
        wide = " OR ".join(f"({x[1]})" for x in parts)
        terms = tuple(dict.fromkeys(t for x in parts for t in x[2]))
    return Plan(forms[0], exact, wide, terms, tuple(fix or ()), forms)


def _plan1(fq, expand, prefix, fix):
    """(exact, wide, terms) FTS expressions of one folded form."""
    toks = fq.split()
    keep = [t for t in toks if t not in STOP]
    toks = keep or toks
    syn = synonyms() if expand else {}
    segs = _segments(toks, syn)
    exact, wide, terms = [], [], []
    for i, seg in enumerate(segs):
        last = prefix and i == len(segs) - 1
        words = seg.split()
        if len(words) == 1:
            fs = _forms(seg)
            e = " OR ".join(_q(f) for f in fs)
            w = [_q(f) for f in fs]
            if last and len(seg) >= 2:
                w.append(_q(seg) + "*")
        else:
            e = _q(seg)
            w = [_q(seg)]
        for alt in (fix or {}).get(seg, ()):
            w += [_q(f) for f in _forms(alt)]
            terms.append(alt)
        for s in syn.get(seg, ()):
            w.append(_q(s))
            terms.append(s)
        terms.append(seg)
        exact.append(f"({e})")
        wide.append("(" + " OR ".join(dict.fromkeys(w)) + ")")
    return " AND ".join(exact), " AND ".join(wide), tuple(dict.fromkeys(terms))


def _osa(a, b, d):
    """Optimal string alignment distance of a and b, or d + 1 once it must exceed d."""
    la, lb = len(a), len(b)
    if abs(la - lb) > d:
        return d + 1
    prev2, prev = None, list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        lo = i
        ai = a[i - 1]
        for j in range(1, lb + 1):
            c = prev[j - 1] + (ai != b[j - 1])
            if prev[j] + 1 < c:
                c = prev[j] + 1
            if cur[j - 1] + 1 < c:
                c = cur[j - 1] + 1
            if prev2 is not None and j > 1 and ai == b[j - 2] and a[i - 2] == b[j - 1] and prev2[j - 2] + 1 < c:
                c = prev2[j - 2] + 1
            cur[j] = c
            if c < lo:
                lo = c
        if lo > d:
            return d + 1
        prev2, prev = prev, cur
    return prev[lb]


def _year_meta(y):
    if not isinstance(y, int) or not 1870 <= y <= 2200:
        return ""
    dec = y // 10 * 10
    return f"{y} {dec}s {dec % 100:02d}s"


def _genres(g):
    return fold(" ".join(x for x in (g or "").split("|") if x))


def _sig(cols):
    return zlib.crc32("\x1f".join(cols).encode())


# bumped when the text folding of the title FTS docs changes: every title's sig changes, so the next sync
# rewrites the whole movies_fts / series_fts once (the normal index sync, no migration). v1: dev80.1 apostrophes
FOLD_V = "f1"
_APOS = frozenset(APOS)


class Themes:
    def __init__(self, db, tmdb=None, catalogs=None):
        self.db = db
        self.tmdb = tmdb
        self.cats = catalogs or {}  # {"movie": Catalog, "series": Catalog}
        db.executescript(SCHEMA)
        dbm._add_col(db, "tmdb_text", "coll_id", "INTEGER")  # no-op once migrated (v6)
        db.commit()
        rd = dbm.reader(db)
        has = {k for k, in rd.execute("SELECT DISTINCT k FROM search_sig").fetchall()}
        self.indexed = {kind: SIG_K[kind] in has for kind in SIG_K}  # False: first sync pending (LIKE only)
        self.gen = 0
        self.plans = Lru(500)
        self.lists = Lru(32)  # ranked id lists (search box + grid pages of one query share it)
        self.vocab = {}  # kind -> (gen, {first char: [terms]})
        self.sync_task = None
        self.dirty = False
        self.synced_at = 0.0
        self.coll_done = False  # collections table rebuilt since start
        self.coll_gen = 0  # bumped when the collections table changes (colls.py drops its index + rows)
        self._coll_tids = None  # (coll_gen, JSON list of member TMDB ids): Movies grid "In a collection" filter
        self.fill_task = None
        self.fill_fail = 0.0
        self.fill_state = {"running": False, "fetched": 0}
        self._stat = (0.0, None)
        self.loop = None
        self.trend = Trend(db, tmdb, self.cats)  # Trending sort ranks: daily TMDB fetch, ticked by _loop
        for c in self.cats.values():
            c.themes = self
            c.on_bump.append(self.poke)

    def start(self):
        self.loop = asyncio.create_task(self._loop())

    async def close(self):
        for t in (self.loop, self.sync_task, self.fill_task):
            if t:
                t.cancel()
        await self.trend.close()

    def ready(self, kind) -> bool:
        return self.indexed.get(kind, False)

    async def _loop(self):
        await asyncio.sleep(20)
        while True:
            try:
                if any(c.ready for c in self.cats.values()):
                    self.poke(0)
                    if (self.tmdb is not None and self.tmdb.on and (self.fill_task is None or self.fill_task.done())
                            and time.time() - self.fill_fail > 600):
                        self.fill_task = asyncio.create_task(self._fill())
                self.trend.tick()  # once a day (first run right after start when none stored)
            except Exception as e:
                log.warning("themes loop: %s", type(e).__name__)
            await asyncio.sleep(900)

    # ---------- index sync ----------
    def poke(self, delay=SYNC_DELAY):
        """Ask for an index sync (catalog bump, fill batch). One runs at a time; a poke meanwhile reruns it."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop (sync tests)
        if self.sync_task is not None and not self.sync_task.done():
            self.dirty = True
            return
        self.sync_task = asyncio.ensure_future(self._sync_later(delay))

    async def _sync_later(self, delay):
        await asyncio.sleep(delay)
        while True:
            self.dirty = False
            try:
                await asyncio.to_thread(self.sync)
            except Exception as e:
                log.warning("theme index sync failed: %s", type(e).__name__)
            if not self.dirty:
                break
            await asyncio.sleep(SYNC_DELAY)

    def _docs(self, rd, kind, old):
        """(id, cols, sig) of the titles of kind whose source fields changed since the last sync (sig is a CRC of
        the raw fields: unchanged titles cost one compare, no folding). Pops every seen id from old."""
        table = "movies" if kind == "movie" else "series"
        rows = rd.execute(
            f"SELECT m.id, m.fname, m.name, m.year, m.genres, m.dgenres, x.alt, x.keywords, x.people, x.coll, x.plot "
            f"FROM {table} m LEFT JOIN tmdb_text x ON x.kind = ? AND x.tmdb_id = m.tmdb_id AND x.ok = 1",
            (TK[kind],))
        for r in rows:
            mid = r[0]
            s = _sig(itertools.chain((FOLD_V,), (str(x) for x in r[1:])))
            if old.pop(mid, None) == s:
                continue
            _, fname, name, year, genres, dgenres, alt, kw, ppl, coll, plot = r
            names = []
            if ppl:
                try:
                    names = [p[1] for p in json.loads(ppl)]
                except (ValueError, TypeError, IndexError):
                    pass
            # fname is the stored fold(name); a name with an apostrophe is folded here (+ its split words, fold_fts)
            title = fold_fts(name) if name and not _APOS.isdisjoint(name) else (fname or fold(name))
            yield mid, (title, fold_fts((alt or "").replace("|", " , ")), fold_fts(coll or ""),
                        fold_fts((kw or "").replace("|", " , ")), fold_fts(" , ".join(names)),
                        _genres(genres) or _genres(dgenres), _year_meta(year), fold_fts(plot or "")), s

    def _people(self, rd, old):
        """(person id, cols, sig) of changed people: cast/crew of the library titles, n = titles (SQL json_each)."""
        q = " UNION ALL ".join(
            f"SELECT p.value ->> 0 AS pid, p.value ->> 1 AS name, p.value ->> 2 AS photo, p.value ->> 3 AS dept "
            f"FROM {t} m JOIN tmdb_text x ON x.kind = '{tk}' AND x.tmdb_id = m.tmdb_id AND x.ok = 1, json_each(x.people) p"
            for t, tk in (("movies", "movie"), ("series", "tv")))
        for pid, name, photo, dept, n in rd.execute(
                f"SELECT pid, MAX(name), MAX(photo), MIN(dept), COUNT(*) FROM ({q}) WHERE pid IS NOT NULL GROUP BY pid"):
            if not isinstance(pid, int) or not name:
                continue
            cols = (name, str(n), photo or "", dept or "")
            s = _sig(cols)
            if old.pop(pid, None) == s:
                continue
            yield pid, cols, s

    def _writer(self):
        path = getattr(self.db, "_path", None)
        if path is None:
            return self.db, False
        c = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        return c, True

    def _apply(self, w, sk, table, cols, docs, old, own):
        """Write changed docs (id -> cols tuple) and drop the rest of old; returns rows changed."""
        changed = list(docs)  # (id, cols, sig) of new/changed rows; docs pops the seen ids from old
        gone = list(old)
        if not changed and not gone:
            return 0
        ins = f"INSERT OR REPLACE INTO {table} (rowid, {', '.join(cols)}) VALUES (?{', ?' * len(cols)})"
        for n in range(0, max(len(changed), len(gone)), WRITE_BATCH):
            part, dels = changed[n:n + WRITE_BATCH], gone[n:n + WRITE_BATCH]
            if own:
                w.execute("BEGIN IMMEDIATE")
            try:
                if dels:
                    w.executemany(f"DELETE FROM {table} WHERE rowid = ?", [(i,) for i in dels])
                    w.executemany("DELETE FROM search_sig WHERE k = ? AND id = ?", [(sk, i) for i in dels])
                if part:
                    w.executemany(ins, [(i,) + tuple(cs) for i, cs, _ in part])
                    w.executemany("INSERT OR REPLACE INTO search_sig (k, id, sig) VALUES (?,?,?)",
                                  [(sk, i, s) for i, _, s in part])
                w.execute("COMMIT") if own else w.commit()
            except BaseException:
                if own:
                    w.execute("ROLLBACK")
                raise
            if own:
                time.sleep(0.005)  # let the app's writer in between batches
        return len(changed) + len(gone)

    def sync(self) -> int:
        """Bring the FTS tables in line with the indexes + tmdb_text (thread). Returns rows changed."""
        t0 = time.time()
        rd = dbm.reader(self.db)
        w, own = self._writer()
        total = 0
        try:
            for kind in ("movie", "series"):
                cat = self.cats.get(kind)
                if cat is not None and not cat.ready:
                    continue
                sk = SIG_K[kind]
                old = dict(rd.execute("SELECT id, sig FROM search_sig WHERE k = ?", (sk,)).fetchall())
                total += self._apply(w, sk, FTS_T[kind], COLS, self._docs(rd, kind, old), old, own)
                self.indexed[kind] = True
            old = dict(rd.execute("SELECT id, sig FROM search_sig WHERE k = 2").fetchall())
            total += self._apply(w, 2, "people_fts", ("name", "n", "photo", "dept"), self._people(rd, old), old, own)
            if (total or not self.coll_done) and self.cats.get("movie") is not None and self.cats["movie"].ready:
                self._collections(rd, w, own)  # ~65 ms on 27k movies: only when the index changed (or first sync)
                self.coll_done = True
        finally:
            if own:
                w.close()
        self.synced_at = time.time()
        if total:
            self.gen += 1
            self.plans.clear()
            self.lists.clear()
            for c in self.cats.values():
                c._bump(True)  # grid search bodies hold the old index
            log.info("theme index: %d rows updated in %.1f s", total, time.time() - t0)
        return total

    @staticmethod
    def coll_rows(rd) -> list:
        """`collections` rows from the movie index + tmdb_text.coll: TMDB collections with >= COLL_MIN library titles.
        key = url-safe slug of the raw name (" Collection" kept; a slug clash adds a crc of the name), art = TMDB id of the most popular part (its
        backdrop is the tile art), pop = that part's popularity, y0 / y1 = year span."""
        groups = {}
        for coll, tid, year, pop, cid in rd.execute(
                "SELECT x.coll, m.tmdb_id, m.year, m.pop, x.coll_id FROM movies m JOIN tmdb_text x "
                "ON x.kind = 'movie' AND x.tmdb_id = m.tmdb_id AND x.ok = 1 WHERE x.coll IS NOT NULL AND x.coll <> ''"):
            g = groups.setdefault(coll, {})
            p = g.get(tid)
            if p is None:
                g[tid] = [year, pop or 0.0, cid]
            else:  # same title from several providers
                p[0] = p[0] or year
                p[1] = max(p[1], pop or 0.0)
                p[2] = p[2] or cid
        out, keys = [], set()
        for name in sorted(groups):
            parts = groups[name]
            if len(parts) < COLL_MIN:
                continue
            base = re.sub(r"[^a-z0-9]+", "-", fold_split(name)).strip("-") or "c"  # slug as before dev80.1
            key = base
            if key in keys:  # two names, one slug (rare: they differ in punctuation / case only): the later one by
                key = f"{base}-{zlib.crc32(name.encode()) & 0xFFFFFF:06x}"  # name gets a suffix fixed per name
            keys.add(key)
            ys = [v[0] for v in parts.values() if isinstance(v[0], int)]
            art, (_, pop, _) = max(parts.items(), key=lambda kv: (kv[1][1], -kv[0]))
            cid = next((v[2] for v in parts.values() if v[2]), None)
            out.append((key, name, len(parts), min(ys) if ys else None, max(ys) if ys else None, art,
                        round(pop, 3), cid))
        return out

    def coll_tids(self, rd) -> str:
        """JSON list of the TMDB ids of movies in a listed collection (Movies grid "In a collection", json_each
        param: ~3 ms per list query vs ~30 ms for the subquery). One (kind, coll) index probe per collection
        (~30 ms on 1k collections), once per collections rebuild (coll_gen). Read pool."""
        hit = self._coll_tids
        g = self.coll_gen
        if hit and hit[0] == g:
            return hit[1]
        try:
            rows = rd.execute("SELECT tmdb_id FROM tmdb_text INDEXED BY tmdb_text_coll WHERE kind = 'movie' "
                              "AND coll IN (SELECT name FROM collections) AND ok = 1").fetchall()
        except sqlite3.OperationalError:  # pre-v6 file: no collections table / index
            rows = []
        v = json.dumps(sorted({r[0] for r in rows if r[0]}))
        self._coll_tids = (g, v)
        return v

    def _collections(self, rd, w, own) -> int:
        """Rebuild `collections` when it differs (one transaction, ~1k rows). Thread (sync). Returns rows."""
        new = self.coll_rows(rd)
        if set(new) == set(rd.execute("SELECT key, name, n, y0, y1, art, pop, coll_id FROM collections").fetchall()):
            return 0
        if own:
            w.execute("BEGIN IMMEDIATE")
        try:
            w.execute("DELETE FROM collections")
            w.executemany("INSERT INTO collections (key, name, n, y0, y1, art, pop, coll_id) VALUES (?,?,?,?,?,?,?,?)",
                          new)
            w.execute("COMMIT") if own else w.commit()
        except BaseException:
            if own:
                w.execute("ROLLBACK")
            raise
        self.coll_gen += 1
        log.info("collections: %d", len(new))
        return len(new)

    # ---------- queries ----------
    def _vocab(self, rd, kind):
        hit = self.vocab.get(kind)
        if hit and hit[0] == self.gen:
            return hit[1]
        by = {}
        for (t,) in rd.execute(f"SELECT DISTINCT term FROM {FTS_T[kind]}_v WHERE col != 'plot' AND col != 'meta'"):
            if len(t) >= 3 and not t.isdigit():
                by.setdefault(t[0], []).append(t)
                if len(t) >= 5:
                    by.setdefault("\0" + t[1:3], []).append(t)
        self.vocab[kind] = (self.gen, by)
        return by

    def _fix(self, rd, kind, fq):
        """Typo pass: {word: [up to 3 close index terms]} for words of fq the index does not hold."""
        by = self._vocab(rd, kind)
        out = {}
        for tok in fq.split():
            if len(tok) < 4 or tok.isdigit() or tok in STOP:
                continue
            if tok in by.get(tok[0], ()):
                continue
            d = 1 if len(tok) <= 6 else 2
            seen = set(by.get(tok[0], ())) | set(by.get("\0" + tok[1:3], ()))
            tok_set = set(tok)
            hits = []
            for t in seen:
                if abs(len(t) - len(tok)) > d or len(set(t) ^ tok_set) > 2 * d + 1:
                    continue
                e = _osa(tok, t, d)
                if e <= d:
                    hits.append((e, -len(t), t))
            if hits:
                hits.sort()
                out[tok] = [h[2] for h in hits[:3] if h[0] == hits[0][0]]  # closest only
        return out

    def plan_for(self, kind, q, rd=None):
        """Plan of q for kind (typo pass when the plain one matches under 3 titles), cached per index gen."""
        forms = qforms(q)
        if not forms or not self.ready(kind):
            return None
        fq = forms[0]
        key = (kind, forms, self.gen)
        hit = self.plans.get(key)
        if hit is not None:
            return hit or None
        p = plan(q)
        rd = rd or dbm.reader(self.db)
        t = FTS_T[kind]
        if p is not None:
            try:
                n = rd.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {t} WHERE {t} MATCH ? LIMIT 3)",
                               (p.wide,)).fetchone()[0]
            except sqlite3.OperationalError:
                n, p = 0, None
            if n < 3:
                fix = self._fix(rd, kind, fq)
                if fix:
                    p2 = plan(q, fix=fix)
                    if p2 is not None:
                        p = p2
        self.plans.put(key, p or False)
        return p

    def ranked(self, kind, q, rd=None):
        """(plan, [title ids], [tiers]) of q for kind, best first, or None (no plan / index not built yet).
        Members: FTS matches of the wide query plus titles whose folded name holds the query (the old search).
        Tier 0 name prefix (also after The/A/An), 1 word start, 2 anywhere (the old order: popularity), then theme
        matches: 3 the words as typed (keywords, cast, plot...), 4 only related terms / prefixes / typo fixes; both by
        score = (exact bm25 + 0.35 x wide bm25) x mild popularity boost.
        Cached per index generation and catalog generation."""
        cat = self.cats.get(kind)
        rd = rd or dbm.reader(self.db)
        p = self.plan_for(kind, q, rd)
        if p is None:
            return None
        key = (kind, p.forms, self.gen, cat.gen if cat else 0, cat.built_at if cat else 0)
        hit = self.lists.get(key)
        if hit is not None:
            return hit
        t, table = FTS_T[kind], "movies" if kind == "movie" else "series"
        w = ", ".join(str(x) for x in WEIGHTS)
        sql = f"SELECT rowid, bm25({t}, {w}) FROM {t} WHERE {t} MATCH ?"
        try:
            wide = dict(rd.execute(sql, (p.wide,)).fetchall())
            exact = dict(rd.execute(sql, (p.exact,)).fetchall()) if p.exact != p.wide else wide
        except sqlite3.OperationalError as e:
            log.info("theme query: %s", e)
            wide, exact = {}, {}
        es = [f.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for f in p.forms]
        cond = " OR ".join(["fname LIKE ? ESCAPE '\\'"] * len(es))
        like = [r[0] for r in rd.execute(f"SELECT id FROM {table} WHERE {cond}", [f"%{e}%" for e in es])]
        ids = list(wide.keys() | set(like))
        rows = []
        for i in range(0, len(ids), 5000):
            part = json.dumps(ids[i:i + 5000])
            rows += rd.execute(f"SELECT id, fname, sname, pop FROM {table} WHERE id IN (SELECT value FROM json_each(?))",
                               (part,)).fetchall()
        fq, wq, more = p.fq, " " + p.fq, p.forms[1:]  # more: apostrophe variants (usually none)
        heads = tuple(h + f for f in p.forms for h in ("", "the ", "a ", "an "))
        out = []
        for mid, fn, sn, pop in rows:
            fn = fn or ""
            pop = pop or 0.0
            if fn.startswith(heads):
                tier = 0
            elif wq in " " + fn or more and any(" " + f in " " + fn for f in more):
                tier = 1
            elif fq in fn or more and any(f in fn for f in more):
                tier = 2
            else:
                tier = 3 if mid in exact else 4
            if tier < 3:
                sc = 0.0
            else:
                sc = (exact.get(mid, 0.0) + wide.get(mid, 0.0) * 0.35) * (1.0 + 0.12 * math.log1p(pop))
            out.append((tier, sc, -pop, sn or "", mid))
        out.sort()
        res = (p, [r[4] for r in out], [r[0] for r in out])
        self.lists.put(key, res)
        return res

    def why(self, rd, kind, p, items):
        """'Why it matched' chip for theme matches (title not matching): {'t': kw|cast|crew|coll|alt|genre|plot, 'v': text}."""
        tk = "movie" if kind == "movie" else "tv"
        ids = [i["tmdb_id"] for i in items if i.get("tmdb_id")]
        texts = {}
        for i in range(0, len(ids), 200):
            part = ids[i:i + 200]
            for row in rd.execute(f"SELECT tmdb_id, alt, keywords, people, coll, plot FROM tmdb_text "
                                  f"WHERE kind = ? AND ok = 1 AND tmdb_id IN ({','.join('?' * len(part))})",
                                  [tk] + part):
                texts[row[0]] = row[1:]
        terms = [t for t in p.terms if t]
        pat = re.compile(r"\b(" + "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)) + r")", re.I) \
            if terms else None

        def hit(s):
            return bool(pat and s and pat.search(fold(s)))

        for it in items:
            if it.get("_tier", 0) < 3:
                continue
            x = texts.get(it.get("tmdb_id"))
            w = None
            if x:
                alt, kw, ppl, coll, plot = x
                if coll and hit(coll):
                    w = {"t": "coll", "v": coll}
                if not w and alt:
                    w = next(({"t": "alt", "v": a} for a in alt.split("|") if hit(a)), None)
                if not w and kw:
                    w = next(({"t": "kw", "v": k} for k in kw.split("|") if hit(k)), None)
                if not w and ppl:
                    try:
                        w = next(({"t": {"d": "dir", "c": "creator"}.get(pp[3], "cast"), "v": pp[1]}
                                  for pp in json.loads(ppl) if hit(pp[1])), None)
                    except (ValueError, TypeError, IndexError):
                        pass
            if not w:
                g = next((g for g in it.get("genres") or () if hit(g)), None)
                if g:
                    w = {"t": "genre", "v": g}
            if not w and x and x[4] and hit(x[4]):
                w = {"t": "plot", "v": ""}
            if w:
                it["why"] = w
        return items

    def people(self, q, n=6, rd=None):
        """(total, top people) whose name matches q (word prefixes), most library titles first."""
        forms = qforms(q)
        if not forms or not self.indexed.get("movie") and not self.indexed.get("series"):
            return 0, []
        fq = forms[0]
        # people_fts holds raw names (FTS splits "O'Brien" into o + brien): a folded word that may be an elided name
        # ("obrien", "donofrio") also tries its split; apostrophe variants of the query OR'd
        m = " OR ".join("(" + " AND ".join(_ptok(t) for t in f.split()) + ")" for f in forms) if len(forms) > 1 \
            else " AND ".join(_ptok(t) for t in fq.split())
        rd = rd or dbm.reader(self.db)
        try:
            rows = rd.execute("SELECT rowid, name, CAST(n AS INTEGER) c, photo, dept FROM people_fts "
                              "WHERE people_fts MATCH ? ORDER BY c DESC, rank LIMIT 200", (m,)).fetchall()
        except sqlite3.OperationalError:
            return 0, []
        # whole-name prefix first ("tom h" -> Tom Hanks before Hanks Tomson), then library titles
        rows.sort(key=lambda r: (not fold(r[1]).startswith(forms), -r[2]))
        return len(rows), [{"id": r[0], "name": r[1], "n": r[2], "dept": r[4] or "",
                            "photo": _img("profile", r[3])}
                           for r in rows[:n]]

    # ---------- TMDB text fill ----------
    def _todo(self, kind, n):
        cat = self.cats[kind]
        k = cat.k
        return [r[0] for r in dbm.reader(self.db).execute(
            f"SELECT m.tmdb_id FROM {k.table} m LEFT JOIN tmdb_text x ON x.kind = ? AND x.tmdb_id = m.tmdb_id "
            "WHERE m.tmdb_id IS NOT NULL AND (x.tmdb_id IS NULL OR (x.ok < 0 AND x.fetched < ?)) "
            "GROUP BY m.tmdb_id ORDER BY MAX(COALESCE(m.pop, 0)) DESC LIMIT ?",
            (k.tmdb, time.time() - TEXT_RETRY, n)).fetchall()]

    @staticmethod
    def trim(kind, d):
        """TMDB answer (keywords, credits, alternative_titles appended) -> tmdb_text columns."""
        tv = kind == "tv"
        kws = (d.get("keywords") or {}).get("results" if tv else "keywords") or []
        kw = [x.get("name") for x in kws if isinstance(x, dict) and x.get("name")][:KW_N]
        title = d.get("name" if tv else "title") or ""
        alts = [d.get("original_name" if tv else "original_title") or ""]
        alts += [x.get("title") or "" for x in (d.get("alternative_titles") or {}).get("results" if tv else "titles") or []
                 if isinstance(x, dict)]
        seen, alt = {fold(title)}, []
        for a in alts:
            fa = fold(a)
            if fa and fa not in seen:
                seen.add(fa)
                alt.append(a.replace("|", " "))
            if len(alt) >= ALT_N:
                break
        cr = d.get("credits") or {}
        ppl, ids = [], set()
        for c in (cr.get("cast") or [])[:CAST_N]:
            if isinstance(c, dict) and c.get("id") and c.get("name") and c["id"] not in ids:
                ids.add(c["id"])
                ppl.append([c["id"], c["name"], c.get("profile_path") or "", "a"])
        crew = (d.get("created_by") or []) if tv else [c for c in cr.get("crew") or [] if c.get("job") == "Director"]
        for c in crew[:3]:
            if isinstance(c, dict) and c.get("id") and c.get("name") and c["id"] not in ids:
                ids.add(c["id"])
                ppl.append([c["id"], c["name"], c.get("profile_path") or "", "c" if tv else "d"])
        coll = "" if tv else ((d.get("belongs_to_collection") or {}).get("name") or "")
        plot = " ".join(x for x in (d.get("overview") or "", d.get("tagline") or "") if x)[:PLOT_MAX]
        return ("|".join(alt), "|".join(k.replace("|", " ") for k in kw), json.dumps(ppl, ensure_ascii=False),
                coll, plot)

    @staticmethod
    def coll_id(kind, d):
        """TMDB collection id of a movie answer (belongs_to_collection.id), None for tv / none."""
        if kind == "tv":
            return None
        c = d.get("belongs_to_collection")
        i = c.get("id") if isinstance(c, dict) else None
        return i if isinstance(i, int) else None

    async def _one(self, kind, tid):
        cat = self.cats[kind]
        tk = cat.k.tmdb
        for attempt in range(5):
            await self.tmdb.slot(TEXT_RATE_BUSY if cat.busy() else TEXT_RATE)
            try:
                r = await self.tmdb.api.get(f"/{tk}/{tid}", params={
                    "language": "en-US", "append_to_response": "keywords,credits,alternative_titles"})
            except Exception as e:  # never str(e): it can hold the request URL
                log.debug("text fill %s: %s", tid, type(e).__name__)
                await asyncio.sleep(2 + attempt * 3)
                continue
            if r.status_code == 200:
                self.fill_state["fetched"] += 1
                try:
                    d = r.json()
                    return (tk, tid, 1, time.time()) + self.trim(tk, d) + (self.coll_id(tk, d),)
                except Exception as e:
                    log.debug("text fill %s: %s", tid, type(e).__name__)
                    return (tk, tid, -1, time.time(), "", "", "[]", "", "", None)
            if r.status_code == 404:
                return (tk, tid, 0, time.time(), "", "", "[]", "", "", None)
            if r.status_code == 429:
                try:
                    wait = float(r.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0
                wait = max(wait, 2) * (2 ** attempt)
                self.tmdb.backoff(wait)
                continue
            return (tk, tid, -1, time.time(), "", "", "[]", "", "", None)
        return (tk, tid, -1, time.time(), "", "", "[]", "", "", None)

    def _store(self, rows):
        self.db.executemany("INSERT OR REPLACE INTO tmdb_text (kind, tmdb_id, ok, fetched, alt, keywords, people, "
                            "coll, plot, coll_id) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        self.db.commit()

    async def _fill(self):
        st = self.fill_state
        st.update(running=True, fetched=0)
        t0, n0, last = time.time(), 0, time.time()
        try:
            for kind in ("movie", "series"):
                cat = self.cats.get(kind)
                if cat is None or not cat.ready:
                    continue
                while True:
                    # the genre fill first (Popular, grids need it); both share the TMDB limiter
                    while any(c.fill_state.get("running") for c in self.cats.values()):
                        await asyncio.sleep(30)
                    ids = await dbm.run(self._todo, kind, TEXT_BATCH)
                    if not ids:
                        break
                    rows = await asyncio.gather(*(self._one(kind, t) for t in ids))
                    if all(r[2] < 0 for r in rows):
                        self.fill_fail = time.time()
                        log.warning("tmdb text fill (%s): batch failed, retry in 10 min", kind)
                        return
                    self._store(rows)
                    n0 += len(rows)
                    if time.time() - last > SYNC_EVERY:
                        last = time.time()
                        self.poke(0)
                    await asyncio.sleep(0.05)
            if n0:
                log.info("tmdb text fill: %d titles in %.0f s", n0, time.time() - t0)
                self.poke(0)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("tmdb text fill stopped: %s", type(e).__name__)
        finally:
            st["running"] = False

    def progress(self, kind) -> dict:
        """Text fill progress of kind: {total, done, pct, running} (counts cached 30 s)."""
        at, hit = self._stat
        if not hit or time.time() - at > 30:
            rd = dbm.reader(self.db)
            hit = {}
            for kd, c in self.cats.items():
                total = rd.execute(f"SELECT COUNT(DISTINCT tmdb_id) FROM {c.k.table} WHERE tmdb_id IS NOT NULL").fetchone()[0]
                done = rd.execute(f"SELECT COUNT(*) FROM tmdb_text WHERE kind = ? AND ok >= 0 AND tmdb_id IN "
                                  f"(SELECT tmdb_id FROM {c.k.table} WHERE tmdb_id IS NOT NULL)", (c.k.tmdb,)).fetchone()[0]
                hit[kd] = {"total": total, "done": done, "pct": round(100 * done / total, 1) if total else 100.0}
            self._stat = (time.time(), hit)
        out = dict(hit.get(kind) or {"total": 0, "done": 0, "pct": 100.0})
        out["running"] = self.fill_state["running"]
        out["indexed"] = self.ready(kind)
        return out

    def learn(self):
        """Search box hint: % of titles with theme data while the fill is not done (TMDB on), else None."""
        if self.tmdb is None or not self.tmdb.on or not self.cats:
            return None
        pct = min(self.progress(k)["pct"] for k in self.cats)
        return pct if pct < 99.5 else None
