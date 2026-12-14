"""Display titles for movie / series cards (display only).

Provider names carry service / quality / language tags ("4K-NF - Cinder (2024)", "EN - Pocketful (2025) (MULTI SUB)",
"D+ - Some Film (2025) JANE ROE") and some are dotted ("Captain.Blue.The.Riddle.2023"). clean() gives the
name to show plus a quality badge ("4K") or None. The raw name stays everywhere else: the index (name,
fname: search, TMDB), sync, favourites, resume and watch keys (kind + id), the Source picker. The
name-sort key (sname, catalog._sname) is built from clean(), so tags never decide the A-Z order.

disp(card) rewrites one outgoing card dict in place: name -> display name, q = badge (raw = the original, on
title details only). Cached per (name, year), so a grid page costs a dict lookup per card.
"""
import re
from functools import lru_cache

# Tag words a leading "TAG - " / "TAG-TAG | " may be made of. Two-letter upper-case words are language codes
# (EN, FR...). Anything else ("AKRO - No Brake", "ZX9 - ...") is a real title and stays.
TAGS = {
    "4K", "UHD", "FHD", "HD", "SD", "HDR", "HEVC", "DV",
    "NF", "D+", "DSNP", "AMZ", "AMZN", "PRIME", "ATV", "ATV+", "APL", "APPLE", "HBO", "MAX", "HMAX", "HULU",
    "PCOK", "PMTP", "PMNT", "PRMT", "P+", "MRVL", "DO", "TOP", "STAN", "CRAV", "SKY", "BBC", "ITV", "MULTI",
    "VOD", "NEW",
}
Q4K = {"4K", "UHD", "2160P"}
LEAD = re.compile(r"^([A-Za-z0-9+]{1,6}(?:-[A-Za-z0-9+]{1,6})*)\s*[-|]\s+(?=\S)")
TAIL_4K = re.compile(r"\s+(?:4K|UHD|2160p)(?=\s*(?:\(\d{4}\))?\s*$)", re.I)
YEAR = re.compile(r"\s*\((\d{4})\)")
WORD = re.compile(r"[A-Za-z]{2,}")
SPACES = re.compile(r"\s{2,}")


def _tag(word: str) -> bool:
    w = word.upper()
    return w in TAGS or (len(w) == 2 and w.isalpha() and word.isupper())


def _undot(s: str) -> str:
    """'Captain.Blue.The.Riddle.2023' -> 'Captain Blue The Riddle 2023'; 'P.L.U.M.B.', '10.21.47', 'D.J.Fox' stay."""
    if " " in s or s.count(".") < 2:
        return s
    parts = [p for p in s.split(".") if p]
    if len(parts) < 3 or sum(1 for p in parts if len(p) >= 3 and WORD.search(p)) < 2:
        return s
    return " ".join(parts)


@lru_cache(maxsize=65536)
def clean(name, year=None):
    """(display name, quality badge or None). Never returns an empty name: falls back to the raw one."""
    raw = name or ""
    s = raw.strip()
    q = None
    m = LEAD.match(s)
    if m:
        words = m.group(1).split("-")
        if all(_tag(w) for w in words):
            if any(w.upper() in Q4K for w in words):
                q = "4K"
            s = s[m.end():]
    u = _undot(s)
    if u != s and year:
        # a dotted name's trailing year: 'Captain Blue The Riddle 2023' -> 'Captain Blue The Riddle'
        u = re.sub(rf"\s+{year}$", "", u)
    s = u
    # "(2016) JANE ROE", "(2013) (JAPANESE ENG-SUB)": the year, then upper-case notes only -> drop the notes
    ym = None
    for ym in YEAR.finditer(s):
        pass
    if ym:
        rest = s[ym.end():]
        if rest.strip() and not re.search(r"[a-z]", rest):
            s = s[:ym.end()]
        if year and ym.group(1) == str(year) and not s[ym.end():].strip():
            s = s[:ym.start()]  # the card shows the year already
    if TAIL_4K.search(s):
        q = "4K"
        s = TAIL_4K.sub("", s)
    s = SPACES.sub(" ", s).strip(" -|:")
    return (s or raw.strip() or raw), q


def disp(card: dict, key: str = "name", raw: bool = False) -> dict:
    """Card dict: name -> display name, q (only when there is a badge), raw = the original when it differs
    (only when asked: title details). In place."""
    orig = card.get(key)
    if not orig or not isinstance(orig, str):
        return card
    s, q = clean(orig, card.get("year") if isinstance(card.get("year"), int) else None)
    if s != orig:
        card[key] = s
        if raw:
            card["raw"] = orig
    if q:
        card["q"] = q
    return card
