"""VOD trailers (0.6-dev81): the YouTube id of a title's trailer for the title page hero.

Dispatcharr already stores one for many titles (custom_properties.youtube_trailer, from the provider): the
movie / series details body carries it as "trailer" (11-char id), zero extra requests. Kid profiles never get it
(kidvod strips the field). The page plays it in a youtube-nocookie iframe (CSP frame-src), never through Zapp,
so trailers cost no provider connection and no server bandwidth.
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
