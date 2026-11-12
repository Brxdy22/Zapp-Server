"""Catalog page search box: live channels + movies + series in one cheap call.

Channels: the in-memory list Channels already holds (no Dispatcharr call when warm), matched on a
case/diacritic-folded name (prefix first, then word start, then anywhere) and on the channel number
(prefix). Movies/series: the local SQLite index, name LIKE with the same escaping as Catalog.list,
prefix / word-start matches first, then popularity. Top N per group plus total counts; answers are
cached per query until the channel list or an index changes.
"""
import re
import unicodedata

from .body import Body

MIN_Q = 2
MAX_Q = 100
TOP = 8
WORD = re.compile(r"\w+")


def fold(s: str) -> str:
    """Lower case, accents dropped, punctuation runs -> one space ('Télé-Ciné 5' -> 'tele cine 5')."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return " ".join(WORD.findall(s))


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
        self.bodies: dict = {}

    def _chan_index(self, data):
        if self._cidx[0] is not data:
            self._cidx = (data, [(fold(c.get("name") or ""), _numstr(c.get("number")), c)
                                 for c in data.get("channels") or ()])
        return self._cidx[1]

    def channels(self, data, q: str):
        """(total, top channels) for query q. Rank: number exact, name prefix, number prefix,
        word start, anywhere; list order (channel number) within a rank."""
        fq = fold(q)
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
        """(total, top titles) of one Catalog for query q (name LIKE, escaped like Catalog.list)."""
        if not cat.ready:
            return 0, []
        t = cat.k.table
        e = self._esc(q)
        any_, pre, word = f"%{e}%", f"{e}%", f"% {e}%"
        total = cat.db.execute(f"SELECT COUNT(*) FROM {t} WHERE name LIKE ? ESCAPE '\\'", (any_,)).fetchone()[0]
        if not total:
            return 0, []
        rows = cat.db.execute(
            f"SELECT {cat._ccols()} FROM {t} WHERE name LIKE ? ESCAPE '\\' "
            f"ORDER BY (CASE WHEN name LIKE ? ESCAPE '\\' OR sname LIKE ? ESCAPE '\\' THEN 0 "
            f"WHEN name LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END), pop DESC, sname, id LIMIT ?",
            (any_, pre, pre, word, TOP)).fetchall()
        return total, [{"kind": x["kind"], "id": x["id"], "name": x["name"], "year": x["year"], "poster": x["poster"]}
                       for x in cat.cards(rows)]

    async def body(self, q: str) -> Body:
        q = " ".join((q or "").split())[:MAX_Q]
        st = self.state
        data = None
        if len(q) >= MIN_Q:
            try:
                data = await st.channels.get()
            except Exception:
                data = st.channels.data  # Dispatcharr down: whatever is cached (maybe nothing)
        m, s = st.catalog, st.series
        key = (q.casefold(), id(data), m.gen, m.built_at, s.gen, s.built_at)
        hit = self.bodies.get(key)
        if hit is not None and hit[0] is data:
            return hit[1]
        if len(q) < MIN_Q:
            res = {"q": q, "channels": {"total": 0, "items": []}, "movies": {"total": 0, "items": []},
                   "series": {"total": 0, "items": []}}
        else:
            ct, ci = self.channels(data, q)
            mt, mi = self.vod(m, q)
            sv, si = self.vod(s, q)
            res = {"q": q, "channels": {"total": ct, "items": ci}, "movies": {"total": mt, "items": mi},
                   "series": {"total": sv, "items": si}}
        res["ready"] = bool(m.ready and s.ready)
        b = Body(res)
        if len(self.bodies) > 300:
            self.bodies.clear()
        self.bodies[key] = (data, b)
        return b
