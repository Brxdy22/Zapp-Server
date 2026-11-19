"""Android TV launcher rows + external player hand-off (0.6-dev53). Device tokens only. See docs/DEVICE_API.md.

GET /api/tv/rows: the device profile's Watch Next items (Continue watching: in-progress + next-up episodes) and
favourite live channels, small and flat, ETag / 304. Rows belong to the PROFILE (household: one main, one kid
profile shared by all TVs), never to a device. A kid profile gets only kid-allowed titles (rating caps, kidvod)
and channels (allowed groups, hidden.view); no VOD cap = no Watch Next items. Built from memoised pieces only.

POST /api/tv/handoff {kind, id}: a short-lived signed play link for an external player (VLC, MX, mpv):
  /api/vod/<movies|episodes>/<id>/play?mode=direct&st=<did>.<m|e><id>.<exp>.<sig>
sig = HMAC-SHA256(per-process random key) of the rest. Start window TTL s; once used it stays good while the
player keeps reading (IDLE s between requests) up to MAX_LIFE s after mint. Bound to one title + one device: a
revoked device kills it, and on use it runs as the device's CURRENT profile (kid rules apply again).
No long-lived token ever goes into the intent.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time

from starlette.responses import JSONResponse, Response

from . import kidvod
from .profiles import DEFAULT
from .titles import disp

log = logging.getLogger("zapp.tvrows")

WATCH_MAX = 20
FAV_MAX = 30
TTL = 300  # s to start playing a minted link
IDLE = 3600  # s a started link may sit idle (player paused) and still work
MAX_LIFE = 8 * 3600  # s after mint: hard end
ACTIVE_MAX = 256
_NS = {"Cache-Control": "no-store"}
_EP = re.compile(r"^S(\d+)E(\d+)(?: · (.*))?$")
_PLAY = re.compile(r"^/api/vod/(movies|episodes)/(\d+)/play$")
_ST = re.compile(r"^(\d{1,9})\.([me])(\d{1,15})\.(\d{1,12})\.([A-Za-z0-9_-]{24})$")

_key = secrets.token_bytes(32)
_active: dict = {}  # sig -> last use (s)


def _err(msg, code, status):
    return JSONResponse({"error": msg, "code": code}, status_code=status, headers=_NS)


def _device(request):
    return request.scope.get("state", {}).get("device")


def _pid(request):
    return request.scope.get("state", {}).get("profile", DEFAULT)


# ---------- signed links ----------
def _sig(msg: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(_key, msg.encode(), hashlib.sha256).digest()[:18]).decode()


def mint(did: int, kind: str, i: int, now=None) -> str:
    exp = int((now or time.time()) + TTL)
    m = f"{did}.{'m' if kind == 'movie' else 'e'}{i}.{exp}"
    return f"{m}.{_sig(m)}"


def check(st: str, path: str, alive, now=None):
    """Device id for a signed link on this exact play path, else None. alive(did) -> bool (not revoked)."""
    if not st or len(st) > 80:
        return None
    m = _ST.match(st)
    p = _PLAY.match(path)
    if not m or not p:
        return None
    did, k, i, exp, sig = int(m.group(1)), m.group(2), m.group(3), int(m.group(4)), m.group(5)
    if (k == "m") != (p.group(1) == "movies") or i != p.group(2):
        return None
    if not hmac.compare_digest(sig, _sig(f"{m.group(1)}.{k}{i}.{m.group(4)}")):
        return None
    now = now or time.time()
    last = _active.get(sig)
    ok = now <= exp or (last is not None and now - last <= IDLE and now <= exp - TTL + MAX_LIFE)
    if not ok or not alive(did):
        return None
    if len(_active) >= ACTIVE_MAX and sig not in _active:
        for s, t in sorted(_active.items(), key=lambda x: x[1])[: ACTIVE_MAX // 4]:
            _active.pop(s, None)
    _active[sig] = now
    return did


def signed_of(scope, path):
    """The ?st= of a play request, or None (cheap: only looked at when the query has st=)."""
    qs = scope.get("query_string") or b""
    if b"st=" not in qs or not path.endswith("/play"):
        return None
    st = mode = None
    for part in qs.decode("latin-1").split("&"):
        k, _, v = part.partition("=")
        if k == "st":
            st = v
        elif k == "mode":
            mode = v
    if st is None:
        return None
    return st if mode == "direct" else ""  # "" = refused (a link works for direct play only)


# ---------- rows ----------
async def _kid_sets(state, pid):
    kd = getattr(state, "kids", None)
    if kd is None or pid not in kd.cfg:
        return None
    if not kd.vod_ok(pid) or getattr(state, "certs", None) is None:
        return frozenset(), frozenset()
    return await kidvod.sets(state, pid)


def _watch(cards, ok):
    out = []
    for c in cards:
        if ok is not None and not ok(c):
            continue
        k = c.get("kind")
        if k not in ("movie", "episode") or type(c.get("id")) is not int:
            continue
        x = {"k": k, "id": c["id"], "t": c.get("name") or "", "pos": int(c.get("pos") or 0),
             "dur": int(c.get("dur") or 0), "u": int(c.get("updated") or 0)}
        if k == "episode":
            if c.get("sid"):
                x["sid"] = c["sid"]
            sub = c.get("sub") or ""
            m = _EP.match(sub)
            if m:
                x["s"], x["e"] = int(m.group(1)), int(m.group(2))
                if m.group(3):
                    x["sub"] = m.group(3)
            elif sub:
                x["sub"] = sub
            if c.get("next"):
                x["next"] = 1
        bd = c.get("backdrop")
        if isinstance(bd, str) and bd.startswith("/api/vod/image/backdrop/"):
            x["img"], x["ar"] = bd.replace("/api/vod/image/backdrop/", "/api/vod/image/card/", 1), 0
        elif isinstance(c.get("poster"), str):
            x["img"], x["ar"] = c["poster"], 1
        out.append(x)
        if len(out) >= WATCH_MAX:
            break
    return out


def _fav_ids(state, pid):
    if pid == DEFAULT and getattr(state, "sync", None) is not None:
        return list(state.sync.local())
    return [r[0] for r in state.db.execute(
        "SELECT channel_id FROM favourites WHERE profile_id = ? ORDER BY pos, channel_id", (pid,))]


async def build(state, pid):
    """The rows answer (dict) for profile pid."""
    kid = await _kid_sets(state, pid)
    ok = None
    if kid is not None:
        ok = kidvod.judge(kid[0], kid[1], getattr(getattr(state, "shows", None), "eps", {}) or {})
    watch = []
    pb = getattr(state, "playback", None)
    if pb is not None and not (kid is not None and not (kid[0] or kid[1])):
        watch = _watch(await pb.resume_list(pid), ok)
    fav = []
    ch = getattr(state, "channels", None)
    if ch is not None:
        try:
            data = await ch.get()
        except Exception:
            data = None
        if data:
            hd = getattr(state, "hidden", None)
            vis = hd.view(data, pid) if hd is not None else data
            by = {c["id"]: c for c in vis.get("channels") or ()}
            for cid in _fav_ids(state, pid):
                c = by.get(cid)
                if c is None:
                    continue
                f = {"id": cid, "n": c.get("name") or ""}
                if c.get("number") is not None:
                    f["num"] = c["number"]
                if c.get("logo_id"):
                    f["img"] = f"/api/logo/{c['logo_id']}"
                fav.append(f)
                if len(fav) >= FAV_MAX:
                    break
    return {"p": pid, "kid": kid is not None, "watch": watch, "fav": fav}


async def rows_route(request):
    if _device(request) is None:
        return _err("TV apps only", "device", 403)
    body = json.dumps(await build(request.app.state, _pid(request)), ensure_ascii=False,
                      separators=(",", ":")).encode()
    tag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
    h = {"Cache-Control": "no-cache", "ETag": tag}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=h)
    return Response(body, media_type="application/json", headers=h)


# ---------- hand-off ----------
def _title(state, kind, i):
    """Title for the external player (one indexed SELECT or a dict hit: on the loop, like /api/favourites)."""
    if kind == "movie":
        r = state.db.execute("SELECT name, year FROM movies WHERE id = ?", (i,)).fetchone()
        if not r:
            return None
        c = disp({"name": r[0], "year": r[1]})
        return c["name"] + (f" ({r[1]})" if r[1] else "")
    shows = getattr(state, "shows", None)
    e = shows.eps.get(i) if shows is not None else None
    if not e:
        return None
    s = disp({"name": e.get("sname") or ""})["name"]
    lab = f"S{e.get('s')}E{e.get('n')}"
    return f"{s} {lab}".strip() + (f" · {e['name']}" if e.get("name") else "")


async def handoff_route(request):
    did = _device(request)
    if did is None:
        return _err("TV apps only", "device", 403)
    raw = await request.body()
    try:
        d = json.loads(raw) if len(raw) <= 256 else None
    except ValueError:
        d = None
    i = d.get("id") if isinstance(d, dict) else None
    kind = d.get("kind") if isinstance(d, dict) else None
    if kind not in ("movie", "episode") or type(i) is not int or not 0 < i < 2 ** 53:
        return JSONResponse({"error": "bad request"}, status_code=400, headers=_NS)
    st = request.app.state
    pid = _pid(request)
    if kind == "episode":
        shows = getattr(st, "shows", None)
        if shows is not None and i not in shows.eps:
            try:
                await shows.episode(i)
            except Exception as e:  # best effort warm-up; the title check below decides
                log.debug("episode %s warm-up failed: %r", i, e)
    kid = await _kid_sets(st, pid)
    if kid is not None and not await kidvod.title_ok(st, "movies" if kind == "movie" else "episodes", i, *kid):
        return _err("not for kid profiles", "kid", 403)
    title = _title(st, kind, i)
    if title is None:
        return JSONResponse({"error": "no such title"}, status_code=404, headers=_NS)
    pb = getattr(st, "playback", None)
    rs = await asyncio.to_thread(pb.resume_of, kind, i, pid) if pb is not None else None
    path = f"/api/vod/{'movies' if kind == 'movie' else 'episodes'}/{i}/play?mode=direct&st={mint(did, kind, i)}"
    return JSONResponse({"path": path, "title": title, "pos": (rs or {}).get("pos", 0), "ttl": TTL}, headers=_NS)


ROUTES = (("/api/tv/rows", rows_route, ["GET"]), ("/api/tv/handoff", handoff_route, ["POST"]))
