"""dev112: skip intro / recap / credits marks for movies and episodes.

Source: the container CHAPTERS the VOD probe already reads (vod._probe asks ffprobe for chapter start/end/title in
the same run: no extra open of the source, no extra probe). chapters() keeps only chapters whose title names a
part to skip, merged per type, sanity-checked by place and length; the result rides the probe info ("marks") and
GET /api/vod/{movies|episodes}/<id>/marks (cached probe only: never probes, never opens the source).
Titles probed before dev112 have no "marks" key: none until their next probe (refresh / source switch).

Recordings: Dispatcharr's comskip runs in "cut" mode here (ads cut out of the MKV, the EDL deleted) and exposes no
EDL or ranges through its API, so there are no ad ranges to skip.

Per series learned intro (prefs skipLearn, profiles.py): {"<series id>:<season>": length} seconds (1.1.3; before:
[start, end], migrated on read), written by the player when the viewer presses Skip intro (+ a correcting seek);
clean_learn() validates and caps it. 1.1.3: episodes also get IntroDB marks (skipdb.py) through .../marks.
"""
import re

TYPES = ("intro", "recap", "credits")
# whole-word title patterns (case-insensitive); a few common non-English names too
_PAT = {
    "recap": re.compile(r"\b(recap|previously|r[uü]ckblick|r[ée]sum[ée]|riassunto|resumen)\b", re.I),
    "credits": re.compile(r"\b(end(ing)?\s*credits?|closing(\s*credits?)?|credits|ending|outro|abspann|"
                          r"g[ée]n[ée]rique\s+de\s+fin)\b", re.I),
    "intro": re.compile(r"\b(intro(duction)?|opening(\s*credits?)?|title\s*sequence|main\s*titles?|vorspann|"
                        r"g[ée]n[ée]rique(\s+de\s+d[ée]but)?|sigla|cabecera)\b", re.I),
}
MIN_LEN = 3.0  # s: shorter chapters are markers, not parts
MAX_LEN = {"intro": 300.0, "recap": 600.0, "credits": 900.0}
MAX_MARKS = 6
MAX_CHAPTERS = 400  # a broken file with thousands of chapters: ignored past this


def kind_of(title) -> str | None:
    """Chapter title -> intro | recap | credits | None. Credits first ("Opening credits" = intro, see below)."""
    if not isinstance(title, str) or not title.strip():
        return None
    t = title.strip()[:80]
    lo = t.lower()
    if lo in ("op", "ed"):  # anime chapter names, only as the whole title
        return "intro" if lo == "op" else "credits"
    if _PAT["recap"].search(t):
        return "recap"
    if re.search(r"\bopening\b", t, re.I):
        return "intro"  # "Opening credits" is the intro
    if _PAT["credits"].search(t):
        return "credits"
    if _PAT["intro"].search(t):
        return "intro"
    return None


def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and 0 <= x < 1e6 else None


def chapters(chs, duration=0.0) -> list:
    """ffprobe chapters [{start_time, end_time, tags: {title}}] -> [{type, start, end}] (s, 1 decimal), sorted.
    Adjacent chapters of one type merge; intro / recap must start in the first 40 %, credits in the
    second half; lengths MIN_LEN..MAX_LEN; at most one mark per type, MAX_MARKS in all."""
    if not isinstance(chs, list) or not chs:
        return []
    dur = _f(duration) or 0.0
    out = []
    for c in chs[:MAX_CHAPTERS]:
        if not isinstance(c, dict):
            continue
        k = kind_of((c.get("tags") or {}).get("title") if isinstance(c.get("tags"), dict) else None)
        s, e = _f(c.get("start_time")), _f(c.get("end_time"))
        if k is None or s is None or e is None or e <= s:
            continue
        if out and out[-1]["type"] == k and abs(s - out[-1]["end"]) < 1.0:
            out[-1]["end"] = e
            continue
        out.append({"type": k, "start": s, "end": e})
    res, seen = [], set()
    for m in out:
        s, e, k = m["start"], m["end"], m["type"]
        if dur > 0:
            e = min(e, dur)
        n = e - s
        if k in seen or n < MIN_LEN or n > MAX_LEN[k]:
            continue
        if dur > 0:
            if k in ("intro", "recap") and s > 0.4 * dur:
                continue
            if k == "credits" and s < 0.5 * dur:
                continue
        seen.add(k)
        res.append({"type": k, "start": round(s, 1), "end": round(e, 1)})
    res.sort(key=lambda m: m["start"])
    return res[:MAX_MARKS]


# ---------- learned intro per series + season (prefs skipLearn) ----------
LEARN_MAX = 200
LEARN_END = 900  # s: an intro ends within the first 15 min
LEARN_LEN = 300  # s: and is at most 5 min long
LEARN_MIN = 5  # s
_LKEY = re.compile(r"^\d{1,10}:\d{1,4}$")


def learn_len(r):
    """One stored learned intro -> its length in s (int) or None. 1.1.3 stores the length (int); older Zapps
    stored [start, end] (migrated on read: end - start)."""
    if type(r) is int:
        n = r
    elif isinstance(r, list) and len(r) == 2 and all(type(x) is int for x in r):
        s, e = r
        if not (0 <= s < e <= LEARN_END):
            return None
        n = e - s
    else:
        return None
    return n if LEARN_MIN <= n <= LEARN_LEN else None


def clean_learn(v):
    """skipLearn cleaner: {"<sid>:<season>": length s} (1.1.3; old [start, end] pairs become end - start),
    LEARN_MIN <= length <= LEARN_LEN. Bad entries are dropped (a stored value never fails the whole prefs row),
    the newest LEARN_MAX kept (insertion order = oldest first). Only a non-dict is refused."""
    if not isinstance(v, dict):
        return None
    out = {}
    for k, r in v.items():
        n = learn_len(r)
        if not isinstance(k, str) or not _LKEY.match(k) or n is None:
            continue
        out.pop(k, None)
        out[k] = n
    if len(out) > LEARN_MAX:
        out = dict(list(out.items())[-LEARN_MAX:])
    return out


JUMPS = (30, 45, 60, 75, 90)  # 1.1.3 skipJump: the plain Skip intro jump (s), missing = 60


def clean_jump(v):
    return v if type(v) is int and v in JUMPS else None


def flag(v):
    """bool pref (skipBtn, skipAuto)."""
    return v if isinstance(v, bool) else None
