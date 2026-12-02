"""Catalog tab shelves (Netflix-style rows): GET /api/vod/shelf?id=&page=&seed=.

ids: new (release year), added (newest in the index), popular (Popular sort),
g:<Genre> (one genre, most popular first), genres (genre tiles, see TILE_GENRES), svc:<Service>:new|pop (see below), because (recommendations for a
recent watch; &seed=0..2 picks the 1st..3rd seed), collections (colls.py shelf). Rows mix movies and series
(alternating). Each shelf is built once (indexed SQL on the local indexes,
up to PER_KIND titles per kind), kept as a list, and served as cached Bodies
per page; everything is dropped when either index bumps its generation
(catalog._bump), when new recommendations arrive, or when the seeds change.

Seeds: the last distinct movies / series from the play log and the merged
resume rows (Zapp + AerioTV), weighted by watched seconds and recency.
Recommendations: TMDB /recommendations ids (tmdb.recs, cached 30 days) mapped
to the library, filled up with a genre-overlap query. A missing TMDB answer
never blocks a request: the row answers from the genre overlap at once and a
background task fetches the ids through the shared rate limiter (tmdb.slot).
Watched and in-progress titles are left out. Never on the /api/playback poll.

later: the local Watch later list (watchlater table, main DB, newest first, never
synced). Its rows and the id set body are dropped on every change (later_gen).
liked: Liked titles (thumbs up), same design on the liked table (liked_gen).

svc:<Service>:new|pop: Latest / Popular row of one streaming service. Dispatcharr's VOD categories are
named per service; services() lists the enabled categories with titles (movie + series counts), minus
the non-service ones (NOT_SERVICE, "... Kids", fewer than SVC_MIN titles), in SVC_FIRST order then
alphabetical (rebuilt per index build). Only those names are valid shelf ids. Rows: same list / body cache
and stamp as the other rows.
svc:<Service>:g:<Genre>: genre row of one service (any of genre_names(Genre)), the service's Popular
order; same list / body cache as the other rows (one indexed category query per kind, cold build only).
svc:<Service>:hero: the service box billboard: up to HERO_N Spotlight slides (playback.slide shape, + overview)
from the first HERO_POOL titles per kind of the pop row, titles with a backdrop first (pop order kept
otherwise), movies and series alternating; one page, local cache rows only (never TMDB per request).
svc:<Service>:allnew|allpop: View all page of the Latest / Popular row: every title of the service (up to
ALL_CAP per kind) in the same order, PAGE_ALL cards per page, plus total and per. Only the raw rows are
kept (one indexed query per kind, ~25 ms for 6000 titles); cards are made per page, so a big service
costs little memory. At most ALL_KEEP of these lists are kept.
similar:<movie|series>:<id>: More like this row of a title page (similar.py ranks it from the local index, theme
text, genres and cached TMDB recommendations; SIM_N titles, 2 pages). The ranked cards are shared by all profiles
(own LRU, SIM_KEEP titles, stamp: both catalog gens + theme index gen + recs gen); per profile, titles it watched
or has in progress move to the row end (seeds' seen set, read at most once per SEED_TTL). A missing TMDB
recommendation list is asked for in the background (never blocks); the row answers from text + genres.
"""
import asyncio
import logging
import threading
import time

from .titles import disp
from . import db as dbm
from .body import Body, Lru
from .playback import RES_MIN
from .profiles import DEFAULT
from . import similar

log = logging.getLogger("zapp.shelves")

PAGE_N = 20
PER_KIND = 60  # titles per kind per shelf (the frontend caps a row at ~60 tiles)
CAP = 120
SEEDS = 3
SEED_TTL = 60.0  # s: seeds re-read at most this often
SEED_POOL = 8  # recent distinct titles considered for seeds
MIN_SECS = 300  # watched seconds before a title counts as watched / seed
HALF_LIFE = 14 * 86400  # seed recency weight
RETRY = 600  # s before a failed TMDB recommendations fetch is tried again
BODIES_MAX = 400  # shelf lists / page bodies kept (LRU each)
WARM_DELAY = 2.0  # s after a catalog bump before the slow rows are rebuilt in the background
LATER_MAX = 500  # titles kept in Watch later / Liked
PER_PROFILE = ("because", "later", "liked")  # rows of one profile; all other rows are shared
KINDS = ("movie", "series")
CARD_KEYS = ("kind", "id", "name", "year", "rating", "poster", "backdrop", "genres", "tag")  # + q (4K badge), qs (probe chips) when set

# streaming service rows: these first (in this order), the rest alphabetical
SVC_FIRST = ("Netflix", "Prime Video", "Disney+", "Hulu", "HBO Max", "Apple TV+", "Paramount+", "Peacock")
NOT_SERVICE = {"uncategorized", "in theaters", "rent/buy"}  # casefolded category names that are no service
SVC_MIN = 6  # titles (movies + series) a service needs for its own box
SVC_SORTS = ("new", "pop", "hero")
HERO_N = 8  # slides per service billboard
HERO_POOL = 16  # pop-row titles per kind considered for them
SLIDE_KEYS = CARD_KEYS + ("overview",)
SVC_ALL = {"allnew": "new", "allpop": "pop"}  # View all sorts -> row sort
PAGE_ALL = 60  # cards per View all page
ALL_CAP = 6000  # titles per kind on a View all page
ALL_KEEP = 4  # View all row lists kept (raw rows, LRU)
PAGES_MAX = 2 * ALL_CAP // PAGE_ALL  # highest page GET /api/vod/shelf accepts (+1)
# genres: Catalog tab genre tiles, one per genre (movie genres, then TV-only ones; same names as the genre rows).
# kind = the list page a tile opens (#/movies or #/series ?g=), art = the most popular title of the genre not
# used by an earlier tile. One page, all tiles; built once per catalog generation like the other rows.
TILE_GENRES = (("Action", "movie"), ("Comedy", "movie"), ("Drama", "movie"), ("Thriller", "movie"),
               ("Science Fiction", "movie"), ("Animation", "movie"), ("Horror", "movie"), ("Romance", "movie"),
               ("Crime", "movie"), ("Documentary", "movie"), ("Family", "movie"), ("Fantasy", "movie"),
               ("Adventure", "movie"), ("Mystery", "movie"), ("History", "movie"), ("War", "movie"),
               ("Western", "movie"), ("Music", "movie"), ("Kids", "series"), ("Reality", "series"))
TILE_POOL = 8  # popular titles per kind looked at per genre for an unused poster
TILE_KEYS = ("name", "kind", "poster", "backdrop", "title")
SIM_KEEP = 300  # similar rows kept (titles)
SIM_BODIES = 600  # similar row pages kept (title x page x profile)


def _pick(c, keys):
    """Card fields to send: keys, plus q (titles.py quality badge) only when the card has one."""
    out = {k: c.get(k) for k in keys}
    if c.get("q"):
        out["q"] = c["q"]
    if c.get("qs"):  # probe chips (quality.py), only when they add to q
        out["qs"] = c["qs"]
    for k in ("sb", "nw"):  # dev93: Subs (probe) / New (added lately) tile badges, only when set
        if c.get(k):
            out[k] = 1
    return out


def is_service(name):
    n = name.strip().casefold()
    return bool(n) and n not in NOT_SERVICE and not n.endswith(" kids") and n != "kids" and ":" not in name


def _is_all(sid):
    """A View all row id (svc:<name>:allnew|allpop)."""
    return sid.startswith("svc:") and sid[4:].partition(":")[2] in SVC_ALL


def service_order(names):
    first = {n.casefold(): i for i, n in enumerate(SVC_FIRST)}
    return sorted(names, key=lambda n: (first.get(n.casefold(), len(first)), n.casefold(), n))


# TMDB movie <-> TV genre names
ALIAS = {
    "Action & Adventure": ("Action", "Adventure"),
    "Sci-Fi & Fantasy": ("Science Fiction", "Fantasy"),
    "War & Politics": ("War",),
    "Kids": ("Family",),
}


def genre_names(g):
    """A genre plus its movie/TV counterparts."""
    out = [g, *ALIAS.get(g, ())]
    out += [tv for tv, ms in ALIAS.items() if g in ms]
    return tuple(dict.fromkeys(out))


def mix(a, b):
    """Alternate two lists (a first), the longer one's tail last."""
    return [x for pair in zip(a, b) for x in pair] + a[len(b):] + b[len(a):]


def pick_seeds(plays, rows, now=None):
    """plays: (kind, item, sid, start, secs) rows of the play log (movie / episode);
    rows: playback.merged() rows. -> ([(kind, id)] seeds, best first, {(kind, id)} watched
    or in progress)."""
    now = now or time.time()
    t = {}  # (kind, id) -> [last, secs, engaged]

    def key(kind, item, sid):
        if kind == "movie":
            s = str(item)
            return ("movie", int(s)) if s.isdigit() else None
        return ("series", int(sid)) if sid else None

    for kind, item, sid, start, secs in plays:
        k = key(kind, item, sid)
        if k:
            g = t.setdefault(k, [0.0, 0.0, False])
            g[0] = max(g[0], start or 0)
            g[1] += secs or 0
    for r in rows:
        kind, item, sid, _n, pos, dur, upd, done = r[:8]
        k = key(kind, item, sid)
        if not k:
            continue
        g = t.setdefault(k, [0.0, 0.0, False])
        g[0] = max(g[0], upd or 0)
        if done or (dur and pos and pos / dur >= RES_MIN):
            g[2] = True
            g[1] = max(g[1], pos or 0, MIN_SECS if done else 0)
    seen = {k for k, g in t.items() if g[2] or g[1] >= MIN_SECS}
    recent = sorted((k for k in seen), key=lambda k: -t[k][0])[:SEED_POOL]
    score = lambda k: min(t[k][1], 4 * 3600) * 0.5 ** (max(now - t[k][0], 0) / HALF_LIFE)  # noqa: E731
    return sorted(recent, key=lambda k: -score(k))[:SEEDS], seen


class Shelves:
    def __init__(self, state):
        self.s = state  # app.state: catalog, series, playback, stats, tmdb, vod
        self.lists = Lru(BODIES_MAX)  # (id, seed) -> (stamp, items, seed card)
        self.bodies = Lru(BODIES_MAX)  # (id, page, seed) -> (stamp, Body)
        self.building = {}  # (id, seed, stamp) -> future: one cold build per row, however many askers
        self.loop = None  # the event loop (worker threads hand TMDB fetches back to it)
        self.warm_task = None
        for cat in (getattr(state, "catalog", None), getattr(state, "series", None)):
            if cat is not None and isinstance(getattr(cat, "on_bump", None), list):
                cat.on_bump.append(self._bumped)
        self.seeds: dict[int, tuple] = {}  # profile id -> (read at, seeds, seen)
        self.recs_gen = 0
        self.tried: dict[tuple, float] = {}  # (kind, tmdb id) -> last failed fetch
        self.task = None
        # per profile: generation (bumped on change, part of the row stamp) and the cached ids Body
        self.later_gen: dict[int, int] = {}
        self.later_body: dict[int, Body] = {}  # GET /api/vod/watchlater/ids answers, dropped on change
        self.liked_gen: dict[int, int] = {}
        self.liked_body: dict[int, Body] = {}  # GET /api/vod/liked/ids answers, dropped on change
        self.svc = (None, {}, None)  # (stamp, {name: (movies, series)}, GET /api/vod/services Body)
        self.sim = Lru(SIM_KEEP)  # (kind, id) -> (stamp, cards): More like this, shared by profiles
        self.sim_bodies = Lru(SIM_BODIES)  # (kind, id, page, pid) -> (stamp, Body)

    def _cat(self, kind):
        return self.s.series if kind == "series" else self.s.catalog

    def changed(self, pid=None):
        """Drop the per-profile copies (Watch later / Liked ids and rows, seeds) of pid, or of every profile."""
        for d in (self.later_body, self.liked_body, self.seeds):
            if pid is None:
                d.clear()
            else:
                d.pop(pid, None)
        for g in (self.later_gen, self.liked_gen):
            for k in ([pid] if pid is not None else list(g)):
                g[k] = g.get(k, 0) + 1

    # ---------- seeds (worker thread, stats connection) ----------
    def _read_seeds(self, pid=DEFAULT):
        pb, st = self.s.playback, self.s.stats
        with st.dblock:
            plays = pb._q("SELECT kind, item, sid, start, secs FROM plays WHERE profile_id = ? "
                          "AND kind IN ('movie', 'episode') ORDER BY start DESC LIMIT 400", pid)
            rows = pb._merged(pid)
            keys, seen = pick_seeds(plays, rows)
            seeds = []
            for kind, i in keys:
                r = pb._q(f"SELECT name, tmdb_id, genres FROM {'movies' if kind == 'movie' else 'series'} "
                          "WHERE id = ?", i)
                if r:
                    seeds.append((kind, i, r[0][0], r[0][1], r[0][2] or ""))
        return seeds, frozenset(seen)

    async def _seeds(self, pid=DEFAULT):
        at, seeds, seen = self.seeds.get(pid) or (0.0, [], frozenset())
        if time.time() - at < SEED_TTL:
            return seeds, seen
        seeds, seen = await asyncio.to_thread(self._read_seeds, pid)
        self.seeds[pid] = (time.time(), seeds, seen)
        return seeds, seen

    # ---------- TMDB recommendations (background) ----------
    def _want(self, keys):
        if self.loop is not None and threading.get_ident() != self.loop_thread:  # _build on the read pool
            self.loop.call_soon_threadsafe(self._want, keys)
            return
        now = time.time()
        keys = [k for k in keys if now - self.tried.get(k, 0) > RETRY]
        if keys and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self._fetch(keys))

    async def _fetch(self, keys):
        tm = self.s.tmdb
        got = False
        for kind, tid in keys:
            busy = getattr(self.s, "vod", None)
            await tm.slot(2 if busy and busy.busy() else 4)
            try:
                v = await tm.recs(kind, tid)
            except Exception as e:  # never str(e): it can hold the request URL
                log.debug("recs %s: %s", tid, type(e).__name__)
                v = None
            if v is None:
                self.tried[(kind, tid)] = time.time()
            else:
                got = True
        if got:
            self.recs_gen += 1

    # ---------- Watch later / Liked (main connection, tiny PK queries) ----------
    # table: "watchlater" or "liked" (fixed names, never user input)
    def _cards(self, table, pid=DEFAULT) -> list:
        db = dbm.reader(self.s.catalog.db)
        rows = db.execute(f"SELECT kind, id FROM {table} WHERE profile_id = ? ORDER BY added DESC, id DESC LIMIT ?",
                          (pid, LATER_MAX)).fetchall()
        by = {}
        for kind in KINDS:
            ids = [i for k, i in rows if k == kind]
            if not ids:
                continue
            cat = self._cat(kind)
            got = db.execute(f"SELECT {cat._ccols()} FROM {cat.k.table} WHERE id IN ({','.join('?' * len(ids))})",
                             ids).fetchall()
            by.update({(kind, c["id"]): c for c in cat.cards(got)})
        return [by[k] for k in rows if k in by]

    def _ids(self, table, pid=DEFAULT) -> Body:
        out = {k: [] for k in KINDS}
        for k, i in dbm.reader(self.s.catalog.db).execute(
                f"SELECT kind, id FROM {table} WHERE profile_id = ? ORDER BY added DESC, id DESC", (pid,)):
            if k in out:
                out[k].append(i)
        return Body(out)

    def _set(self, table, kind, i, on, pid=DEFAULT) -> bool:
        if kind not in KINDS:
            return False
        db, cat = self.s.catalog.db, self._cat(kind)
        if on:
            if cat.ready and not db.execute(f"SELECT 1 FROM {cat.k.table} WHERE id = ?", (i,)).fetchone():
                return False
            db.execute(f"INSERT OR IGNORE INTO {table} (profile_id, kind, id, added) VALUES (?, ?, ?, ?)",
                       (pid, kind, i, time.time()))
            db.execute(f"DELETE FROM {table} WHERE profile_id = ? AND (kind, id) NOT IN "
                       f"(SELECT kind, id FROM {table} WHERE profile_id = ? ORDER BY added DESC, id DESC LIMIT ?)",
                       (pid, pid, LATER_MAX))
        else:
            db.execute(f"DELETE FROM {table} WHERE profile_id = ? AND kind = ? AND id = ?", (pid, kind, i))
        db.commit()
        return True

    def later_cards(self, pid=DEFAULT) -> list:
        """Watch later cards of profile pid, newest first; titles gone from the library left out."""
        return self._cards("watchlater", pid)

    def later_ids(self, pid=DEFAULT) -> Body:
        """{"movie": [ids], "series": [ids]}: what the title page / preview buttons need."""
        b = self.later_body.get(pid)
        if b is None:
            b = self.later_body[pid] = self._ids("watchlater", pid)
        return b

    def later_set(self, kind, i, on, pid=DEFAULT) -> bool:
        """Add / remove one title. False: unknown kind, or a title the (built) index does not have."""
        if not self._set("watchlater", kind, i, on, pid):
            return False
        self.later_gen[pid] = self.later_gen.get(pid, 0) + 1
        self.later_body.pop(pid, None)
        return True

    def liked_cards(self, pid=DEFAULT) -> list:
        """Liked cards of profile pid, newest first; titles gone from the library left out."""
        return self._cards("liked", pid)

    def liked_ids(self, pid=DEFAULT) -> Body:
        b = self.liked_body.get(pid)
        if b is None:
            b = self.liked_body[pid] = self._ids("liked", pid)
        return b

    def liked_set(self, kind, i, on, pid=DEFAULT) -> bool:
        if not self._set("liked", kind, i, on, pid):
            return False
        self.liked_gen[pid] = self.liked_gen.get(pid, 0) + 1
        self.liked_body.pop(pid, None)
        return True

    # ---------- dev116 (F7): TMDB id lookups for the Trakt watchlist (scrobble.py; read pool) ----------
    def tmdb_of(self, kind, i):
        """(found, tmdb id or None) of one library title."""
        if kind not in KINDS:
            return False, None
        cat = self._cat(kind)
        try:
            r = dbm.reader(cat.db).execute(f"SELECT tmdb_id FROM {cat.k.table} WHERE id = ?", (i,)).fetchone()
        except Exception:  # index not built yet
            return False, None
        return (True, r[0] or None) if r else (False, None)

    def cards_of(self, pairs) -> list:
        """[(kind, id)] -> lean cards in the same order (titles gone from the library left out)."""
        by = {}
        for kind in KINDS:
            ids = [i for k, i in pairs if k == kind]
            if not ids:
                continue
            cat = self._cat(kind)
            got = dbm.reader(cat.db).execute(
                f"SELECT {cat._ccols()} FROM {cat.k.table} WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
            by.update({(kind, c["id"]): c for c in cat.cards(got)})
        return [by[k] for k in pairs if k in by]

    def by_tmdb(self, pairs) -> list:
        """[(kind, tmdb id)] -> [(kind, id)] of the library titles with those TMDB ids, same order; ids the library
        lacks left out (one title per id: the lowest library id)."""
        got = {}
        for kind in KINDS:
            tids = list(dict.fromkeys(t for k, t in pairs if k == kind))
            if not tids:
                continue
            cat = self._cat(kind)
            rd = dbm.reader(cat.db)
            for n in range(0, len(tids), 500):
                part = tids[n:n + 500]
                try:
                    rows = rd.execute(f"SELECT tmdb_id, MIN(id) FROM {cat.k.table} WHERE tmdb_id IN "
                                      f"({','.join('?' * len(part))}) GROUP BY tmdb_id", part).fetchall()
                except Exception:  # index not built yet
                    rows = []
                got.update({(kind, t): (kind, i) for t, i in rows})
        return [got[p] for p in pairs if p in got]

    # ---------- streaming services (category names, one grouped query per kind, cached per generation) ----------
    def _services(self):
        m, s = self.s.catalog, self.s.series
        stamp = (m.built_at, s.built_at)  # categories / links change only on an index build (not on fill bumps)
        if self.svc[0] == stamp:
            return self.svc
        cnt = {}
        for i, cat in enumerate((m, s)):
            for name, n in cat.cat_counts():
                if is_service(name):
                    cnt.setdefault(name, [0, 0])[i] += n
        names = service_order([x for x, (a, b) in cnt.items() if a + b >= SVC_MIN])
        by = {x: tuple(cnt[x]) for x in names}
        body = Body({"services": [{"name": x, "movies": by[x][0], "series": by[x][1]} for x in names],
                     "ready": m.ready or s.ready})
        self.svc = (stamp, by, body)
        return self.svc

    def services(self) -> Body:
        """GET /api/vod/services: [{name, movies, series}] in box order, plus ready."""
        return self._services()[2]

    async def aservices(self):
        """_services(), its grouped count queries (once per index build) on the read pool."""
        m, s = self.s.catalog, self.s.series
        if self.svc[0] == (m.built_at, s.built_at):
            return self.svc
        return await dbm.run(self._services)

    def _svc_id(self, sid):
        """svc:<name>:new|pop|hero|allnew|allpop|g:<Genre> -> (name, sort) for a listed service, else None
        (service names never hold a colon: is_service)."""
        if not sid.startswith("svc:"):
            return None
        name, _, sort = sid[4:].partition(":")
        ok = sort in SVC_SORTS or sort in SVC_ALL or (sort.startswith("g:") and 2 < len(sort) <= 40)
        if not ok or name not in self._services()[1]:
            return None
        return name, sort

    # ---------- shelves (built on the read pool, db.run: indexed SQL on per-thread read connections, cached) ----------
    def _build(self, sid, seed_i, seeds, seen, pid=DEFAULT):
        m, s = self.s.catalog, self.s.series
        if sid == "later":
            return self.later_cards(pid), None
        if sid == "liked":
            return self.liked_cards(pid), None
        if sid in ("new", "added", "popular"):
            return mix(m.shelf(sid, n=PER_KIND), s.shelf(sid, n=PER_KIND))[:CAP], None
        if sid.startswith("svc:"):
            name, sort = self._svc_id(sid)
            if sort in SVC_ALL:  # raw rows tagged by kind, cards made per page (_all_page)
                srt = SVC_ALL[sort]
                return mix([(m, r) for r in m._cat_rows(name, srt, ALL_CAP)],
                           [(s, r) for r in s._cat_rows(name, srt, ALL_CAP)]), None
            if sort.startswith("g:"):
                gs = genre_names(sort[2:])
                return mix(m.cat_genre(name, gs, PER_KIND), s.cat_genre(name, gs, PER_KIND))[:CAP], None
            if sort == "hero":
                art = lambda xs: [x for x in xs if x["backdrop"]] + [x for x in xs if not x["backdrop"]]  # noqa: E731
                return mix(art(m.cat_slides(name, HERO_POOL)), art(s.cat_slides(name, HERO_POOL)))[:HERO_N], None
            return mix(m.cat_shelf(name, sort, PER_KIND), s.cat_shelf(name, sort, PER_KIND))[:CAP], None
        if sid == "genres":
            return self._tiles(m, s), None
        if sid.startswith("g:"):
            gs = genre_names(sid[2:])
            return mix(m.shelf("genre", gs, n=PER_KIND), s.shelf("genre", gs, n=PER_KIND))[:CAP], None
        # because
        if seed_i >= len(seeds):
            return [], None
        kind, i, name, tid, genres = seeds[seed_i]
        seed = disp({"kind": kind, "id": i, "name": name})
        other = "movie" if kind == "series" else "series"
        skip = {x for k, x in seen if k == kind} | {i}
        skip_o = {x for k, x in seen if k == other}
        own, oc = self._cat(kind), self._cat(other)
        primary = []
        ids = self.s.tmdb.recs_cached(kind, tid) if tid else None
        if ids is None and tid and self.s.tmdb.on:
            self._want([(kind, tid)] + [(k, t) for k, _i, _n, t, _g in seeds if t and (k, t) != (kind, tid)
                                        and self.s.tmdb.recs_cached(k, t) is None])
        if ids:
            primary = own.tmdb_cards(ids, skip)
        gs = [g for g in genres.split("|") if g]
        have = {c["id"] for c in primary}
        primary += own.overlap(gs, max(PER_KIND - len(primary), 0), skip | have)
        og = list(dict.fromkeys(x for g in gs for x in genre_names(g)))
        return mix(primary[:PER_KIND], oc.overlap(og, PER_KIND // 2, skip_o))[:CAP], seed

    @staticmethod
    def _tiles(m, s):
        """Genre tiles: {name, kind, poster, backdrop, title} per TILE_GENRES entry with titles; art from the
        genre's most popular titles (movies first for movie genres), each title used once."""
        out, used = [], set()
        for g, kind in TILE_GENRES:
            gs = genre_names(g)
            cats = (m, s) if kind == "movie" else (s, m)
            pick = None
            for cat in cats:
                for c in cat.shelf("genre", gs, n=TILE_POOL):
                    if (c["kind"], c["id"]) in used or not (c["poster"] or c["backdrop"]):
                        continue
                    pick = c
                    break
                if pick:
                    break
            if pick is None:
                continue  # no title with art in this genre: no tile
            used.add((pick["kind"], pick["id"]))
            out.append({"name": g, "kind": kind, "poster": pick["poster"], "backdrop": pick["backdrop"],
                        "title": pick["name"]})
        return out

    async def body(self, sid, page=0, seed_i=0, pid=DEFAULT):
        """Body for one shelf page, None for an unknown id. A cached page answers on the loop; a cold row
        (SQL + cards) and a View all page (cards query) are built on the read pool (db.run).
        because / later / liked are per profile (pid is part of their cache keys); every other row is shared."""
        if self.loop is None:
            self.loop, self.loop_thread = asyncio.get_running_loop(), threading.get_ident()
        if sid.startswith("similar:"):
            return await self._similar(sid, page, pid)
        if sid == "collections":  # colls.py: TMDB collections in the library, lately watched ones first (per profile)
            co = getattr(self.s, "colls", None)
            if co is None:
                return None
            _, seen = await self._seeds(pid)
            return await co.shelf(page, pid, seen)
        if sid == "trakt":  # dev116 (F7): Trakt watchlist titles the library has (scrobble.py, per profile)
            tr = getattr(self.s, "trakt", None)
            return await tr.shelf(self, page, pid) if tr is not None else None
        if sid.startswith("svc:"):
            await self.aservices()
        if not (sid in ("new", "added", "popular", "because", "later", "liked", "genres") or (sid.startswith("g:") and len(sid) > 2)
                or self._svc_id(sid)):
            return None
        stamp = (self.s.catalog.gen, self.s.series.gen, self.recs_gen)
        seeds, seen = (), frozenset()
        own = sid in PER_PROFILE
        if sid == "because":
            seeds, seen = await self._seeds(pid)
            stamp += (tuple(x[:2] for x in seeds), seen)
        elif sid == "later":
            seed_i = 0
            stamp += (self.later_gen.get(pid, 0),)
        elif sid == "liked":
            seed_i = 0
            stamp += (self.liked_gen.get(pid, 0),)
        else:
            seed_i = 0
        if own:  # profile in the key: profiles never share these rows / pages
            seed_i = (seed_i, pid)
        bk = (sid, page, seed_i)
        hit = self.bodies.get(bk)
        if hit and hit[0] == stamp:
            return hit[1]
        lk = (sid, seed_i)
        got = self.lists.get(lk)
        if not got or got[0] != stamp:
            fk = lk + (stamp,)
            f = self.building.get(fk)
            if f is None:
                f = self.building[fk] = asyncio.ensure_future(
                    dbm.run(self._build, sid, seed_i[0] if own else seed_i, seeds, seen, pid))
                f.add_done_callback(lambda _f, fk=fk: self.building.pop(fk, None))
            items, seed = await asyncio.shield(f)
            got = self.lists.put(lk, (stamp, items, seed))
        items = got[1]
        if _is_all(sid):
            with self.lists.lock:  # most recent last; only ALL_KEEP View all lists kept
                olds = [k for k in self.lists if _is_all(k[0])]
                for k in olds[:-ALL_KEEP]:
                    del self.lists[k]
            b = Body({"items": await dbm.run(self._all_page, items, page), "page": page,
                      "more": (page + 1) * PAGE_ALL < len(items), "seed": None, "total": len(items), "per": PAGE_ALL})
            self.bodies.put(bk, (stamp, b))
            return b
        if sid == "genres":  # one page: every tile
            b = Body({"items": [{k: c.get(k) for k in TILE_KEYS} for c in items] if page == 0 else [],
                      "page": page, "more": False, "seed": None})
            self.bodies.put(bk, (stamp, b))
            return b
        keys = SLIDE_KEYS if sid.endswith(":hero") and sid.startswith("svc:") else CARD_KEYS
        part = [_pick(c, keys)
                for c in items[page * PAGE_N:(page + 1) * PAGE_N]]
        b = Body({"items": part, "page": page, "more": (page + 1) * PAGE_N < len(items), "seed": got[2]})
        self.bodies.put(bk, (stamp, b))
        return b

    # ---------- More like this (title page row) ----------
    @staticmethod
    def sim_id(sid):
        """similar:<movie|series>:<id> -> (kind, id), else None."""
        p = sid.split(":")
        if len(p) != 3 or p[1] not in KINDS or not p[2].isdigit() or len(p[2]) > 15:
            return None
        return p[1], int(p[2])

    def _sim_build(self, kind, mid):
        """Cards of the titles most like (kind, mid) (read pool). Wants the title's TMDB recommendations in the
        background when they are not cached yet (used on the next build, recs_gen bump)."""
        cat = self._cat(kind)
        rd = dbm.reader(cat.db)
        th = getattr(self.s, "themes", None)
        tm = getattr(self.s, "tmdb", None)
        recs = None
        if tm is not None and getattr(tm, "on", False):
            r = rd.execute(f"SELECT tmdb_id FROM {cat.k.table} WHERE id = ?", (mid,)).fetchone()
            tid = r[0] if r else None
            if tid:
                recs = tm.recs_cached(kind, tid)
                if recs is None:
                    self._want([(kind, tid)])
        rows = similar.rank(rd, kind, mid, cat._ccols(), bool(th and th.ready(kind)), recs or None)
        return [_pick(c, CARD_KEYS) for c in cat.cards(rows)]

    async def _similar(self, sid, page, pid):
        p = self.sim_id(sid)
        if p is None:
            return None
        if self.loop is None:
            self.loop, self.loop_thread = asyncio.get_running_loop(), threading.get_ident()
        kind, mid = p
        th = getattr(self.s, "themes", None)
        stamp = (self.s.catalog.gen, self.s.series.gen, self.recs_gen, th.gen if th else 0)
        got = self.sim.get(p)
        if not got or got[0] != stamp:
            fk = ("similar", p, stamp)
            f = self.building.get(fk)
            if f is None:
                f = self.building[fk] = asyncio.ensure_future(dbm.run(self._sim_build, kind, mid))
                f.add_done_callback(lambda _f, fk=fk: self.building.pop(fk, None))
            got = self.sim.put(p, (stamp, await asyncio.shield(f)))
        cards = got[1]
        _, seen = await self._seeds(pid)
        late = tuple(i for i, c in enumerate(cards) if (c["kind"], c["id"]) in seen)
        bk = (kind, mid, page, pid)
        hit = self.sim_bodies.get(bk)
        if hit and hit[0] == (stamp, late):
            return hit[1]
        if late:  # watched / in progress for this profile: still listed, after the rest
            ls = set(late)
            cards = [c for i, c in enumerate(cards) if i not in ls] + [cards[i] for i in late]
        b = Body({"items": cards[page * PAGE_N:(page + 1) * PAGE_N], "page": page,
                  "more": (page + 1) * PAGE_N < len(cards), "seed": None})
        self.sim_bodies.put(bk, ((stamp, late), b))
        return b

    # ---------- warm-up after a catalog bump ----------
    def _bumped(self):
        """Catalog._bump hook (event loop): rebuild the slow rows in the background, so the next visit
        finds them cached. Debounced: one run per burst (both kinds bump, fill batches)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self.warm_task is None or self.warm_task.done():
            self.warm_task = loop.create_task(self._warm())

    def _warm_ids(self):
        """(id, seed, profile): because (every seed of each profile with seeds read lately, else the default
        profile) and the View all lists people opened (still kept)."""
        out = [("because", i, p) for p in (list(self.seeds) or [DEFAULT]) for i in range(SEEDS)]
        out += [(k[0], k[1], DEFAULT) for k in list(self.lists.keys()) if _is_all(k[0])]
        return out

    async def _warm(self):
        await asyncio.sleep(WARM_DELAY)
        for sid, seed, pid in self._warm_ids():
            try:
                await self.body(sid, 0, seed, pid)
            except Exception as e:  # warm-up is best effort
                log.debug("warm %s: %s", sid, type(e).__name__)

    @staticmethod
    def _all_page(items, page):
        """One View all page: cards for the (catalog, row) pairs of that page, one cards() call per kind."""
        part = items[page * PAGE_ALL:(page + 1) * PAGE_ALL]
        out = [None] * len(part)
        for cat in dict.fromkeys(c for c, _r in part):
            at = [i for i, (c, _r) in enumerate(part) if c is cat]
            for i, card in zip(at, cat.cards([part[i][1] for i in at])):
                out[i] = _pick(card, CARD_KEYS)
        return out
