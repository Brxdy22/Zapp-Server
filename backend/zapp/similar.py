"""More like this: titles similar to one movie / series (title page row), shelf id similar:<movie|series>:<id>.

Ranked here from what the library already holds, never a TMDB call per request:
- text (themes.py FTS index): one weighted bm25 query with the title's own TMDB keywords, people (cast,
  directors / creators), collection, title words and its rarest plot words (a word in more than DF_MAX
  plots says nothing; character names and places are the useful ones). Same collection and keywords weigh most.
- genres: overlap (Jaccard) with the most popular titles that share any genre (GENRE_POOL), so a title
  without TMDB text still gets a row.
- TMDB recommendations, only when already cached (the Because row / title page fill them).
- small nudges: release year distance, rating, popularity.
One row per film: the title itself and copies of it (same TMDB id, else same folded name + year: one per
provider) are left out, duplicates collapse to the best scored one. Same kind only (movies for a movie).
Pure SQL + Python on a read connection (shelves.py runs it on the read pool and caches the result).
"""
import json
import math

from .search import fold
from .themes import FTS_T, STOP, TK, _q

SIM_N = 40  # titles per row (2 shelf pages)
TEXT_POOL = 300  # FTS matches read
GENRE_POOL = 1500  # most popular titles scored for genre overlap
GENRE_N = 250
KW_MAX = 20  # keywords of the title used
PEOPLE_MAX = 6  # people used (top cast first, then directors / creators)
PLOT_WORDS = 10  # rarest plot words used
DF_MAX = 400  # a plot / title word in more docs than this is too common to say anything
# TMDB keywords on 1000+ titles (or only about the making): they match half the library and say little
KW_SKIP = frozenset(("based on novel or book", "woman director", "duringcreditsstinger", "aftercreditsstinger",
                     "sequel", "prequel", "remake", "based on true story", "biography", "3d animation",
                     "black and white", "short film", "based on comic", "based on play or musical", "new york city",
                     "los angeles california", "london england", "live action and animation", "independent film"))
# bm25 column weights, COLS order: title, alt, coll, kw, people, genres, meta, plot
W = (3.0, 1.0, 8.0, 2.0, 2.0, 0.0, 0.0, 1.5)


def _gs(g):
    return frozenset(x for x in (g or "").split("|") if x)


def _words(s, n=0):
    return [w for w in dict.fromkeys(fold(s).split()) if len(w) >= (n or 3) and not w.isdigit() and w not in STOP]


def _rare(rd, table, col, words, limit):
    """Words of col with 1 < docs <= DF_MAX (one fts5vocab lookup per word), rarest first."""
    if not words:
        return []
    got = []
    for w in words[:60]:
        r = rd.execute(f"SELECT doc FROM {table}_v WHERE term = ? AND col = ?", (w, col)).fetchone()
        if r and 1 < r[0] <= DF_MAX:
            got.append((r[0], w))
    got.sort()
    return [w for _, w in got[:limit]]


def match_expr(rd, kind, name, kw, people, coll, plot):
    """FTS5 query (OR of column-filtered groups) for one title's text, or '' when it has none."""
    t = FTS_T[kind]
    parts = []
    if coll and fold(coll):
        parts.append("{coll} : " + _q(fold(coll)))
    kws = [k for k in dict.fromkeys(fold(x) for x in (kw or "").split("|")) if k and k not in KW_SKIP][:KW_MAX]
    if kws:
        parts.append("{kw} : (" + " OR ".join(_q(k) for k in kws) + ")")
    names = [fold(p) for p in people if p and fold(p)][:PEOPLE_MAX]
    if names:
        parts.append("{people} : (" + " OR ".join(_q(p) for p in names) + ")")
    tw = _rare(rd, t, "title", _words(name), 4)
    if tw:
        parts.append("{title alt} : (" + " OR ".join(_q(w) for w in tw) + ")")
    pw = _rare(rd, t, "plot", _words(plot, 4), PLOT_WORDS)
    if pw:
        parts.append("{plot} : (" + " OR ".join(_q(w) for w in pw) + ")")
    return " OR ".join(parts)


def rank(rd, kind, mid, ccols, text_ready=True, recs=None):
    """[_ccols() rows] of the titles most like title mid of kind, best first (up to SIM_N), [] for an unknown id.
    ccols: Catalog._ccols(); text_ready: the theme index is built; recs: cached TMDB recommendation ids or None."""
    table = "movies" if kind == "movie" else "series"
    me = rd.execute(f"SELECT id, tmdb_id, fname, name, year, genres, dgenres FROM {table} WHERE id = ?",
                    (mid,)).fetchone()
    if not me:
        return []
    _, tid, fname, name, year, genres, dgenres = me
    my_gs = _gs(genres) or _gs(dgenres)
    my_fn = fname or fold(name)
    text = {}
    if text_ready:
        x = rd.execute("SELECT keywords, people, coll, plot FROM tmdb_text WHERE kind = ? AND tmdb_id = ? AND ok = 1",
                       (TK[kind], tid)).fetchone() if tid else None
        kw, ppl, coll, plot = x or ("", "[]", "", "")
        people = []
        try:
            people = [p[1] for p in json.loads(ppl or "[]")]
        except (ValueError, TypeError, IndexError):
            pass
        q = match_expr(rd, kind, name, kw, people, coll, plot)
        if q:
            t = FTS_T[kind]
            try:
                text = dict(rd.execute(f"SELECT rowid, -bm25({t}, {', '.join(map(str, W))}) s FROM {t} "
                                       f"WHERE {t} MATCH ? ORDER BY s DESC LIMIT ?", (q, TEXT_POOL + 1)).fetchall())
            except Exception:  # sqlite3.OperationalError: odd text; genres still answer
                text = {}
    gen = {}
    if my_gs:
        g = sorted(my_gs)[:8]
        score = " + ".join("(instr(genres, ?) > 0)" for _ in g)
        gen = dict(rd.execute(
            f"SELECT id, sc FROM (SELECT id, pop, ({score}) AS sc FROM "
            f"(SELECT id, pop, genres FROM {table} ORDER BY pop DESC, id DESC LIMIT ?)) "
            f"WHERE sc > 0 ORDER BY sc DESC, pop DESC, id DESC LIMIT ?",
            [f"|{x}|" for x in g] + [GENRE_POOL, GENRE_N]).fetchall())
    rec_pos = {}
    if recs:
        ids = [r for r in recs if isinstance(r, int)][:60]
        if ids:
            pos = {r: i for i, r in enumerate(ids)}
            for i, rt in rd.execute(f"SELECT id, tmdb_id FROM {table} WHERE tmdb_id IN ({','.join('?' * len(ids))})",
                                    ids):
                rec_pos[i] = 1.0 - pos[rt] / len(ids)
    cand = set(text) | set(gen) | set(rec_pos)
    cand.discard(mid)
    if not cand:
        return []
    rows = rd.execute(f"SELECT {ccols}, fname, pop, few, dgenres FROM {table} WHERE id IN "
                      f"(SELECT value FROM json_each(?))", (json.dumps(list(cand)),)).fetchall()
    tmax = max(text.values(), default=0.0) or 1.0
    pmax = math.log1p(max((r[-3] or 0.0) for r in rows) if rows else 0.0) or 1.0
    scored = []
    for r in rows:
        i, nm, yr, rating, rt = r[0], r[1], r[2], r[3], r[5]
        rfn, pop, few = r[-4], r[-3] or 0.0, r[-2]
        if (tid and rt == tid) or (yr == year and (rfn or fold(nm)) == my_fn):
            continue  # the title itself on another provider
        s_text = text.get(i, 0.0) / tmax if i in text else 0.0
        cg = _gs(r[6]) or _gs(r[-1])
        jac = len(my_gs & cg) / len(my_gs | cg) if my_gs and cg else 0.0
        rec = rec_pos.get(i)
        if s_text <= 0 and jac < 0.34 and rec is None:
            continue  # one shared genre out of many: not alike enough
        sc = 5.0 * s_text + 2.5 * jac + (2.5 + 1.5 * rec if rec is not None else 0.0)
        if isinstance(year, int) and isinstance(yr, int):
            sc += 0.8 * math.exp(-abs(year - yr) / 10.0)
        if rating and not few:
            sc += 0.5 * min(max((rating - 5.0) / 3.5, 0.0), 1.0)
        sc += 0.4 * math.log1p(pop) / pmax
        dup = (("t", rt), ("n", rfn or fold(nm), yr)) if rt else (("n", rfn or fold(nm), yr),)
        scored.append((-sc, i, dup, r[:9]))
    scored.sort(key=lambda x: (x[0], x[1]))
    out, seen = [], set()
    for _, _, dup, row in scored:
        if any(k in seen for k in dup):  # one row per film: a provider copy (same TMDB id or same name + year)
            continue
        seen.update(dup)
        out.append(row)
        if len(out) >= SIM_N:
            break
    return out
