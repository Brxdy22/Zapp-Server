"""VOD trailers (0.6-dev81): the YouTube id of a title's trailer for the title page hero.

Dispatcharr already stores one for many titles (custom_properties.youtube_trailer, from the provider): the
movie / series details body carries it as "trailer" (11-char id), zero extra requests. Kid profiles never get it
(kidvod strips the field). The page plays it in a youtube-nocookie iframe (CSP frame-src), never through Zapp,
so trailers cost no provider connection and no server bandwidth.
dev83: a title without a stored id asks GET /api/vod/trailer (TMDB /videos, best YouTube trailer, cached 30 days,
a miss 1 day), only when the page would play it.
"""
import re

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
# watch?v=<id>, youtu.be/<id>, /embed/<id>, /shorts/<id>, /v/<id>
_URL = re.compile(r"(?:youtu\.be/|[?&]v=|/embed/|/shorts/|/v/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")


def yt_id(v):
    """YouTube video id (11 chars) from an id or a YouTube URL, else None."""
    if not isinstance(v, str):
        return None
    s = v.strip()
    if _ID.match(s):
        return s
    if len(s) > 300 or ("youtu" not in s and "/embed/" not in s):
        return None
    m = _URL.search(s)
    return m.group(1) if m else None


def of_props(cp):
    """Trailer id from Dispatcharr custom_properties (dict), else None."""
    if not isinstance(cp, dict):
        return None
    return yt_id(cp.get("youtube_trailer")) or yt_id(cp.get("trailer"))


# ---------- TMDB fallback (dev83): a title with no stored id asks TMDB /videos once (cached 30 days) ----------
_TYPES = {"Trailer": 2, "Teaser": 1}
RATE = 4  # requests / s through the shared TMDB limiter (cache misses only)


def trim_videos(d):
    """Best YouTube trailer key of a TMDB /videos answer, False when it has none (cached as a miss)."""
    best, top = None, None
    for v in (d or {}).get("results") or []:
        if not isinstance(v, dict) or v.get("site") != "YouTube" or v.get("type") not in _TYPES:
            continue
        k = yt_id(v.get("key"))
        if not k:
            continue
        size = v.get("size") if isinstance(v.get("size"), int) else 0
        rank = (_TYPES[v["type"]], v.get("official") is True, (v.get("iso_639_1") or "en") == "en", size,
                str(v.get("published_at") or ""))
        if top is None or rank > top:
            best, top = k, rank
    return best or False


def _key(kind, tid):
    return f"tmdb:videos:{'tv' if kind == 'series' else 'movie'}:{tid}"  # own key: details cache untouched


async def find(tmdb, kind, tid):
    """Trailer id for a TMDB movie / tv id: the cache, else one /videos call (shared limiter). None: none / no key."""
    if not tmdb.on or not tid:
        return None
    key = _key(kind, tid)
    hit = tmdb._cached(key)
    if hit is None:
        await tmdb.slot(RATE)
        tk = "tv" if kind == "series" else "movie"
        hit = await tmdb._tmdb(key, f"/{tk}/{tid}/videos", {"language": "en-US"}, trim_videos)
    return hit if isinstance(hit, str) else None
