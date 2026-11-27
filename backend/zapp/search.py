"""Catalog page search box: live channels + movies + series + people in one cheap call.

Channels: the in-memory list Channels already holds (no Dispatcharr call when warm), matched on a
case/diacritic-folded name (prefix first, then word start, then anywhere) and on the channel number
(prefix). Movies/series: the local SQLite index, folded name (fname) LIKE with the same escaping
as Catalog.list, prefix / word-start matches first, then popularity; once the theme index is built (themes.py)
also theme matches (keywords, cast, plot, synonyms, typo pass) after the title matches, with a 'why' chip.
People: cast and crew of the library (themes.people). Top N per group plus total counts; answers are cached per
query until the channel list or an index changes.
"""
import re
import unicodedata

from . import db as dbm
from .body import Body, Lru

MIN_Q = 2
MAX_Q = 100
TOP = 8
PEOPLE = 5
WORD = re.compile(r"\w+")


# Latin letters NFKD does not split (no combining mark): plain-letter spelling
LATIN_X = str.maketrans({"æ": "ae", "œ": "oe", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ħ": "h", "ı": "i"})
# dev80.1: apostrophes in every spelling keyboards / providers use (straight, curly, modifier letters, backtick,
# acute, prime, fullwidth). fold() drops them ("Don't" -> "dont", "O'Brien" -> "obrien"); fold_split() is the
# pre-dev80.1 rule (they split words: "don t"), still used for query variants and stable collection slugs.
APOS = "'’‘‛ʼʻʹ`´′＇"
_APOS_RE = re.compile(f"[{APOS}]")
_AND_N = re.compile(f"(?<=\\w)[{APOS}][nN](?:[{APOS}]|(?!\\w))")  # "Rock'n'Roll" / "Rock'n Roll": 'n' is a word
_DROP = {**LATIN_X, **{ord(c): None for c in APOS}}
_SPLIT = {**LATIN_X, **{ord(c): " " for c in APOS}}
# old-style query words split off an apostrophe ("don t", "mary s", "o brien"): joined back by qforms()
CLITIC_AFTER = frozenset(("s", "t", "d", "m", "ll", "re", "ve"))
CLITIC_BEFORE = frozenset(("o", "d", "l"))
# a query's LAST word is often half typed ("the man in t..."): it joins only as the t of a n't word, or (s, d, m,
# ll, re, ve) after a word of 3+ letters ("mary s" -> "marys"; "i m" stays: "im" would match half the library)
NT = frozenset("don can won isn aren wasn weren didn doesn hasn haven hadn couldn wouldn shouldn ain mustn needn".split())


def _latin(c) -> bool:
    o = ord(c)
    return o < 0x250 or 0x1E00 <= o <= 0x1EFF


def unaccent(s: str) -> str:
    """Lower case with Latin accents dropped, everything else kept ('Étoile du Nord' -> 'etoile du nord'): the
    name-sort key base (catalog._sname, group names), so É sorts with E, not after Z. Same Latin rule as fold()."""
    s = s or ""
    if s.isascii():
        return s.lower()
    out, base = [], ""
    for c in unicodedata.normalize("NFKD", s.casefold().translate(LATIN_X)):
        if unicodedata.combining(c):
            if base and _latin(base):
                continue
        else:
            base = c
        out.append(c)
    return unicodedata.normalize("NFC", "".join(out))


def fold(s: str) -> str:
    """Lower case, accents dropped, apostrophes dropped, other punctuation runs -> one space
    ('Télé-Ciné 5' -> 'tele cine 5', "Don’t Stop" -> 'dont stop', "O'Brien" -> 'obrien').
    NFKD; combining marks dropped only after a Latin letter, so other scripts stay intact (NFC again).
    Used on both sides (titles once at index time, the query per call) so they always agree."""
    s = s or ""
    if s.isascii():  # fast path: most titles
        s = s.lower()
        if "'" in s or "`" in s:
            s = _AND_N.sub(" n ", s).replace("'", "").replace("`", "")
        return " ".join(WORD.findall(s))
    return _fold_u(_AND_N.sub(" n ", s), _DROP)


def fold_split(s: str) -> str:
    """The pre-dev80.1 fold: apostrophes split words like other punctuation ("Don't" -> 'don t')."""
    s = s or ""
    if s.isascii():
        return " ".join(WORD.findall(s.lower()))
    return _fold_u(s, _SPLIT)


def fold_fts(s: str) -> str:
    """fold() for a theme-index (FTS) column, plus the split words of its apostrophe words ("O'Brien" ->
    'obrien o brien'): word searches that matched the old index ('brien') still match. No apostrophe: fold(s)."""
    f = fold(s)
    if not s or not _APOS_RE.search(s):
        return f
    have = set(f.split())
    extra = [w for w in dict.fromkeys(fold_split(s).split()) if w not in have]
    return f + " " + " ".join(extra) if extra else f


def _join_clitics(fs: str) -> str:
    """'don t stop' -> 'dont stop', 'mary s house' -> 'marys house', 'o brien' -> 'obrien', 'don t' -> 'dont' (an
    old-style query: the apostrophe typed as a space). A last word joins only by the NT rule above ('the man in t' stays)."""
    toks = fs.split()
    if len(toks) < 2:
        return fs
    out = []
    i = 0
    while i < len(toks):
        t = toks[i]
        last = i == len(toks) - 1
        if out and t in CLITIC_AFTER and (not last or (out[-1] in NT if t == "t" else len(out[-1]) >= 3)):
            out[-1] += t  # "i d do" -> "id do"; a leading "d" ("d artagnan") joins forward below
        elif t in CLITIC_BEFORE and i + 1 < len(toks):
            out.append(t + toks[i + 1])
            i += 1
        else:
            out.append(t)
        i += 1
    return " ".join(out)


def qforms(q: str) -> tuple:
    """Folded forms a query matches on (first = fold(q), the main one): + the split fold when it typed an apostrophe
    (matches a title index built before dev80.1), + clitics joined ('don t' -> 'dont'). Usually just (fold(q),)."""
    f = fold(q)
    if not f:
        return ()
    out = [f]
    sp = fold_split(q) if _APOS_RE.search(q) else f
    if sp != f:
        out.append(sp)
    j = _join_clitics(sp)
    if j not in out:
        out.append(j)
    return tuple(out)


def _fold_u(s: str, table) -> str:
    out, base = [], ""
    for c in unicodedata.normalize("NFKD", s.casefold().translate(table)):
        if unicodedata.combining(c):
            if base and _latin(base):
                continue
        else:
            base = c
        # keep letters, digits, marks and '_' (same set as \w on ASCII); the rest splits words
        out.append(c if c == "_" or unicodedata.category(c)[0] in "LNM" else " ")
    return " ".join(unicodedata.normalize("NFC", "".join(out)).split())


def clean_q(q) -> str:
    """The one query cleanup of every search field (Dashboard search box, Movies / Series grids): whitespace
    runs -> one space, trimmed, at most MAX_Q chars. Matching itself always goes through fold() (titles and
    query alike), so case, accents, apostrophes (' or ’) and punctuation never decide a match."""
    return " ".join((q or "").split())[:MAX_Q]


def _numstr(n):
    if n is None:
        return ""
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    return str(n)


class Search:
    def __init__(self, state):
        self.state = state
        self._cidx = (None, [])  # (channels data, [(folded name, number str, channel)])
        self.bodies = Lru(300)  # (q, channels, index gens) -> (channels data, Body)

    def _chan_index(self, data):
        if self._cidx[0] is not data:
            self._cidx = (data, [(fold(c.get("name") or ""), _numstr(c.get("number")), c)
                                 for c in data.get("channels") or ()])
        return self._cidx[1]

    def channels(self, data, q: str):
        """(total, top channels) for query q. Rank: number exact, name prefix, number prefix,
        word start, anywhere; list order (channel number) within a rank."""
        fs = qforms(q)
        fq = fs[0] if fs else ""
        more = fs[1:]  # apostrophe variants (usually none): best rank of any form
        num = q.strip().replace(",", ".")
        isnum = bool(re.fullmatch(r"\d+(\.\d+)?", num))
        if not fq and not isnum:
            return 0, []
        hits = []
        wq = " " + fq
        for i, (fn, ns, c) in enumerate(self._chan_index(data) if data else ()):
            if isnum and ns == num:
                r = 0
            elif fq and fn.startswith(fq):
                r = 1
            elif isnum and ns.startswith(num):
                r = 2
            elif fq and wq in " " + fn:
                r = 3
            elif fq and fq in fn:
                r = 4
            else:
                r = 5
            if more and r > 1:
                for f in more:
                    r = min(r, 1 if fn.startswith(f) else 3 if " " + f in " " + fn else 4 if f in fn else 5)
            if r == 5:
                continue
            hits.append((r, i, c))
        hits.sort(key=lambda h: (h[0], h[1]))
        out = [{"id": c["id"], "number": _numstr(c.get("number")) or None, "name": c.get("name") or "",
                "logo": f"/api/logo/{c['logo_id']}" if c.get("logo_id") else None} for _, _, c in hits[:TOP]]
        return len(hits), out

    @staticmethod
    def _esc(s):
        return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def vod(self, cat, q: str):
        """(total, top titles) of one Catalog for query q. Theme index ready (themes.py): titles matching the
        query first (prefix, word start, anywhere, then popularity), then theme matches (keywords, cast, plot,
        synonyms...) by score, each with a 'why' chip. Else the plain title search below."""
        th = getattr(cat, "themes", None)
        if th is not None and cat.ready:
            rd = cat.rd()
            rk = th.ranked(cat.k.kind, q, rd)
            if rk is not None:
                return self._themed(cat, th, rk, rd)
        return self._plain(cat, q)

    @staticmethod
    def _themed(cat, th, rk, rd):
        p, ids, tiers = rk
        if not ids:
            return 0, []
        top = ids[:TOP]
        got = {r[0]: r for r in rd.execute(f"SELECT {cat._ccols()} FROM {cat.k.table} WHERE id IN "
                                           f"({','.join('?' * len(top))})", top)}
        rows = [got[i] for i in top if i in got]
        tier = dict(zip(top, tiers))
        items = [{"kind": x["kind"], "id": x["id"], "name": x["name"], "year": x["year"], "poster": x["poster"],
                  "tmdb_id": r[5], "genres": x["genres"], "_tier": tier[r[0]]} for x, r in zip(cat.cards(rows), rows)]
        th.why(rd, cat.k.kind, p, items)
        for it in items:
            for f in ("tmdb_id", "genres", "_tier"):
                it.pop(f, None)
        return len(ids), items

    def _plain(self, cat, q: str):
        """(total, top titles) of one Catalog for query q: fname (folded name) LIKE the folded query,
        escaped like Catalog.list. Rank: prefix (also after a leading article), word start, anywhere;
        a query with punctuation ('100%') puts titles holding it as typed first."""
        fs = qforms(q)
        if not cat.ready or not fs:
            return 0, []
        t, rd = cat.k.table, cat.rd()
        es = [self._esc(f) for f in fs]
        like = "fname LIKE ? ESCAPE '\\'"
        where = " OR ".join([like] * len(es))  # one form unless the query has apostrophe variants (qforms)
        anys = [f"%{e}%" for e in es]
        total = rd.execute(f"SELECT COUNT(*) FROM {t} WHERE {where}", anys).fetchone()[0]
        if not total:
            return 0, []
        raw = any(not (c.isalnum() or c.isspace() or c == "_") for c in q)
        heads = [p for e in es for p in (f"{e}%", f"the {e}%", f"a {e}%", f"an {e}%")]
        starts = [f"% {e}%" for e in es]
        rank = (f"(CASE WHEN {' OR '.join([like] * len(heads))} THEN 0 WHEN {' OR '.join([like] * len(starts))} "
                "THEN 1 ELSE 2 END)")
        first = "name NOT LIKE ? ESCAPE '\\', " if raw else ""
        args = anys + ([f"%{self._esc(q)}%"] if raw else []) + heads + starts + [TOP]
        rows = rd.execute(
            f"SELECT {cat._ccols()} FROM {t} WHERE {where} "
            f"ORDER BY {first}{rank}, pop DESC, sname, id LIMIT ?",
            args).fetchall()
        return total, [{"kind": x["kind"], "id": x["id"], "name": x["name"], "year": x["year"], "poster": x["poster"]}
                       for x in cat.cards(rows)]

    async def body(self, q: str, pid=None, vod=True) -> Body:
        """vod False (a kid profile without Movies / Series): channels only."""
        q = clean_q(q)
        st = self.state
        data = None
        if len(q) >= MIN_Q:
            try:
                data = await st.channels.get()
            except Exception:
                data = st.channels.data  # Dispatcharr down: whatever is cached (maybe nothing)
            hid = getattr(st, "hidden", None)
            if hid is not None and pid is not None:
                data = hid.view(data, pid)  # hidden channels / groups never show in search
        m, s = st.catalog, st.series
        th = getattr(st, "themes", None)
        key = (q.casefold(), id(data), m.gen, m.built_at, s.gen, s.built_at, th.gen if th else 0, vod)
        hit = self.bodies.get(key)
        if hit is not None and hit[0] is data:
            return hit[1]
        if len(q) < MIN_Q:
            res = {"q": q, "channels": {"total": 0, "items": []}, "movies": {"total": 0, "items": []},
                   "series": {"total": 0, "items": []}, "people": {"total": 0, "items": []}}
        elif not vod:
            ct, ci = self.channels(data, q)
            res = {"q": q, "channels": {"total": ct, "items": ci}, "movies": {"total": 0, "items": []},
                   "series": {"total": 0, "items": []}, "people": {"total": 0, "items": []}}
        else:
            ct, ci = self.channels(data, q)
            # index scans (title LIKE + theme FTS): on the read pool, the event loop stays free
            (mt, mi), (sv, si), (pt, pi), learn = await dbm.run(
                lambda: (self.vod(m, q), self.vod(s, q), th.people(q, PEOPLE) if th else (0, []),
                         th.learn() if th else None))
            res = {"q": q, "channels": {"total": ct, "items": ci}, "movies": {"total": mt, "items": mi},
                   "series": {"total": sv, "items": si}, "people": {"total": pt, "items": pi}}
            if learn is not None:
                res["learn"] = learn
        res["ready"] = bool(m.ready and s.ready)
        b = Body(res)
        self.bodies.put(key, (data, b))
        return b
