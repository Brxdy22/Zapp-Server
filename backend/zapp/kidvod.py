"""Kid profile VOD cap, enforced on the server for every VOD answer (0.6-dev50). Runs only for a kid profile
whose caps allow some VOD (main.app middleware); everyone else never reaches this module.

1. Title ids in the path (/api/vod/movies/<id>/..., /series/<id>/..., /episodes/<id>/...: details, info, play,
   segments, subs, seasons, release): the title (an episode: its series) must be in the allowed set, else 403.
   dev77: an old id Dispatcharr made again (404 backstop, vod_remap) whose new id is allowed goes through, so the
   page / player follows it as for everyone; a new id outside the sets stays 403.
   Title page bodies lose "trailer" (dev81: kids never get trailers).
2. JSON answers of the other VOD paths (shelves, collections, search, Continue watching, watch later, liked,
   played, History, My Zapp /api/playback, person pages, title pages): every card {kind: movie|series|episode,
   id} outside the allowed sets is dropped wherever it sits; person pages filter their two id lists. The
   request goes in without Accept-Encoding / If-None-Match so the body comes back plain, then is re-encoded.
   The grid lists (/api/vod/movies, /api/vod/series, dev111 smart rows .../row) are filtered in SQL (catalog.list cap) so paging holds.
Allowed sets: certs.Certs.aallowed (memo per cap and ratings generation).
"""
import json
import re

from . import kids

_ID = re.compile(r"^/api/vod/(movies|series|episodes)/(\d+)(?:/|$)")
LISTS = ("/api/vod/movies", "/api/vod/series", "/api/vod/movies/row", "/api/vod/series/row")  # dev111 rows: SQL cap too
FILTER = ("/api/vod/", "/api/search", "/api/history", "/api/playback")
_DROP_IN = {b"accept-encoding", b"if-none-match"}
_DROP_OUT = {b"content-length", b"etag", b"content-encoding"}


def cut(o, ok):
    """o without the cards ok() refuses (lists at any depth)."""
    if isinstance(o, list):
        return [cut(x, ok) for x in o if not isinstance(x, dict) or ok(x)]
    if isinstance(o, dict):
        return {k: cut(v, ok) for k, v in o.items()}
    return o


def judge(M, S, eps):
    """ok(card) for allowed movie ids M, series ids S; eps: episode id -> {"sid"} (shows.eps)."""

    def ok(x):
        kind, i = x.get("kind"), x.get("id")
        if type(i) is not int or kind not in ("movie", "series", "episode"):
            return True
        if kind == "movie":
            return i in M
        if kind == "series":
            return i in S
        sid = x.get("sid") or (eps.get(i) or {}).get("sid")
        return sid in S

    return ok


def person_cut(o, M, S):
    if isinstance(o, dict):
        o = dict(o)
        o["items"] = [x for x in o.get("items") or [] if x.get("id") in M]
        o["series"] = [x for x in o.get("series") or [] if x.get("id") in S]
    return o


async def sets(state, pid):
    kd, ce = state.kids, state.certs
    m, t = kd.ranks.get(pid, (0, 0))
    M = await ce.aallowed("movie", m) if m else frozenset()
    S = await ce.aallowed("series", t) if t else frozenset()
    return M, S


async def title_ok(state, kind, i, M, S) -> bool:
    if kind == "movies":
        return i in M
    if kind == "series":
        return i in S
    shows = getattr(state, "shows", None)
    if shows is None:
        return False
    e = shows.eps.get(i)
    if e is None:
        try:
            e = await shows.episode(i)
        except Exception:
            e = None
    return bool(e) and e.get("sid") in S


async def moved_ok(state, kind, i, M, S) -> bool:
    """A refused id that is gone from the index and lives on under an allowed new id (backstop / vod_remap).
    Movies / series: a primary key read or two; episodes: the backstop's lookup (one cached episode list read).
    Only on the 403 path of a kid profile."""
    bs = getattr(state, "backstop", None)
    if bs is None:
        return False
    if kind in ("movies", "series"):
        k, allowed = ("movie", M) if kind == "movies" else ("series", S)
        try:
            if state.db.execute(f"SELECT 1 FROM {'movies' if k == 'movie' else 'series'} WHERE id = ?",
                                (i,)).fetchone():
                return False  # still listed: a real refusal
        except Exception:
            return False
        n = bs.lookup(k, i)
        return n is not None and n != i and n in allowed
    shows = getattr(state, "shows", None)
    if shows is None or shows.eps.get(i) is not None:
        return False  # a known episode of a refused series
    try:
        n = await bs.episode(i)
    except Exception:
        return False
    return n is not None and n != i and await title_ok(state, "episodes", n, M, S)


async def handle(state, scope, receive, send, call):
    """Serve a kid request on a VOD path through call(scope, receive, send) with the cap applied."""
    path = scope.get("path", "")
    pid = scope.get("state", {}).get("profile")
    ce = getattr(state, "certs", None)
    if ce is not None:
        ce.wake()  # at most once a minute: the ratings backfill catches up while kids use VOD
    M, S = await sets(state, pid)
    m = _ID.match(path)
    if m and not (await title_ok(state, m.group(1), int(m.group(2)), M, S)
                  or await moved_ok(state, m.group(1), int(m.group(2)), M, S)):
        return await kids.forbid(send)
    if m and not path.endswith("/details"):
        return await call(scope, receive, send)  # play / segments / subs / info / seasons: no title cards
    if path in LISTS or not path.startswith(FILTER):
        return await call(scope, receive, send)
    scope = dict(scope)
    scope["headers"] = [(k, v) for k, v in scope.get("headers") or () if k not in _DROP_IN]
    start, chunks = {}, []
    ok = judge(M, S, getattr(getattr(state, "shows", None), "eps", {}) or {})
    person = path.startswith("/api/vod/person/")

    async def grab(msg):
        if msg["type"] == "http.response.start":
            start.update(msg)
            return
        if msg["type"] != "http.response.body":
            return await send(msg)
        chunks.append(msg.get("body", b""))
        if msg.get("more_body"):
            return
        body = b"".join(chunks)
        hdrs = start.get("headers") or []
        ctype = next((v for k, v in hdrs if k == b"content-type"), b"")
        if start.get("status") == 200 and ctype.startswith(b"application/json") and body:
            try:
                o = json.loads(body)
                o = person_cut(o, M, S) if person else cut(o, ok)
                if m and isinstance(o, dict):
                    o.pop("trailer", None)  # dev81: no trailers on a kid profile (title page body)
                body = json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode()
            except ValueError:
                pass
        h = [(k, v) for k, v in hdrs if k not in _DROP_OUT] + [(b"content-length", str(len(body)).encode())]
        await send({**start, "headers": h})
        await send({"type": "http.response.body", "body": body})

    await call(scope, receive, grab)
