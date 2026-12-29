"""zapp ASGI app: API + built frontend with SPA fallback."""
import asyncio
import contextlib
import datetime as dt
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import time
from pathlib import Path

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Route

from . import auth, config, db, devices, dvr, dvrplay, dvrslots, edge, kids, kidvod, profiles, remap, reports, sports, srcinfo, state, tvapp, tvfetch, tvrows, vodcache, vodjobs
from . import tvsched
from . import skipdb
from . import health as zhealth
from . import helper as zhelper
from .certs import Certs
from .profiles import DEFAULT, of as _pid
from .body import Body
from .reqbody import capped as _capped_body
from .catalog import SORTS, WATCH, Catalog
from .colls import Colls
from .channels import Channels, profile_ids
from .dispatcharr import Dispatcharr
from .guide import Guide
from . import guide as guide_mod
from .live import Live
from .logos import Logos
from .search import Search, clean_q
from .themes import Themes
from . import settings as zsettings
from . import trailer as trailer_mod
from .settings import Settings
from . import osubs as zosubs
from . import scrobble as zscrob
from . import native as znative
from .shelves import PAGES_MAX, Shelves
from .shows import Shows
from .quality import Quality
from .sources import ROUTES as SOURCE_ROUTES, Sources
from .hidden import ROUTES as HIDDEN_ROUTES, Hidden
from .chancolls import ROUTES as CHANCOLL_ROUTES, ChanColls
from .playback import Playback
from .history import History, REMOVE_MAX
from .stats import Stats
from .sync import FavSync
from .dwatch import DWatch
from .backstop import Backstop, is404
from .tmdb import IMG_CC, Tmdb
from . import vod as zvodmod
from .vodfetch import VodCache
from .vod import (BUSY, MAX_AUDIO, MODES, SEG, Overloaded, SlotStuck, SourceBusy, SourceMoved, UpstreamDown, Vod,
                  ok_viewer)

_log = logging.getLogger("zapp")

cfg = config.load()


async def health(request):
    """Always 200 (the process is up). upstream: a cheap throttled probe only while Dispatcharr is marked down."""
    dc = getattr(request.app.state, "dc", None)
    if dc is not None and dc.down_since is not None:
        await dc.probe()
    up = "down" if dc is not None and dc.down_since is not None else "ok"
    return JSONResponse({"ok": True, "name": "zapp", "upstream": up}, headers={"Cache-Control": "no-store"})


async def health_deep(request):
    """dev149 container HEALTHCHECK: 200 when Dispatcharr answers (cached state, no new request) and, while a live
    channel runs, a segment was written in the last 60 s; else 503 {"ok": false, "why": [...]}. Cheap: stat only."""
    st = request.app.state
    why = []
    dc = getattr(st, "dc", None)
    if dc is not None and dc.down_since is not None:
        await dc.probe()
        if dc.down_since is not None:
            why.append("upstream")
    lv = getattr(st, "live", None)
    if lv is not None and any(j.alive and j.proc is not None for j in lv.jobs.values()):
        age = zhealth.newest_segment_age(lv.root)
        if age is None or age > 60:
            why.append("segments")
    return JSONResponse({"ok": not why, "why": why}, status_code=503 if why else 200,
                        headers={"Cache-Control": "no-store"})


async def live_decode_error(request):
    """dev149: a player reports a decode error on this channel (TV contract). After LIVE_TRANSCODE_AFTER of them
    (0 = off, default) its video is re-encoded: {"transcode": bool, "restart": bool}."""
    ch = await _channel(request)
    out = await request.app.state.live.decode_error(ch["uuid"])
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


async def stats(request):
    """?profile=all|<id>: whose usage numbers (default: the active profile)."""
    body = await request.app.state.stats.response_body(profiles.scope_param(request))
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})


async def playback(request):
    body = await request.app.state.playback.response_body(request.query_params.get("pop") == "1",
                                                          profiles.scope_param(request), _pid(request))
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})


_channels_body = (None, None)  # (data, Body): encoded + gzipped once per refresh


async def channels(request):
    global _channels_body
    try:
        data = await request.app.state.channels.get()
        own = request.app.state.hidden.body(data, _pid(request))  # this profile's hidden channels / groups out
        if own is not None:
            return own.response(request)
        if _channels_body[0] is not data:
            _channels_body = (data, Body(data))
        return _channels_body[1].response(request)
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)


async def dvr_recordings(request):
    """DVR list + counts (dvr.py, 10 s cache). A kid profile gets only rows an adult marked kid OK."""
    d = getattr(request.app.state, "dvr", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    k = getattr(request.app.state, "kids", None)
    try:
        b = await d.body(k is not None and k.is_kid(_pid(request)))
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    # dev100: content ETag (the list is cached 10 s server side): a Recordings page re-read costs a 304
    raw = json.dumps(b, separators=(",", ":")).encode()
    etag = '"' + hashlib.blake2b(raw, digest_size=8).hexdigest() + '"'
    h = {"Cache-Control": "private, no-cache", "ETag": etag}
    if etag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=h)
    return Response(raw, media_type="application/json", headers=h)


async def dvr_status(request):
    """{count, recording, scheduled, free_gb, low, min_gb, warn_gb, disk} for the Server tab (dev104: low = free
    below dvrWarnFreeGb). Kid profiles: refused (kids DENY)."""
    d = getattr(request.app.state, "dvr", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    try:
        b = await d.status()
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    return JSONResponse(b, headers={"Cache-Control": "no-store"})


async def dvr_guard(request):
    """dev96 DVR slot guard (dvrslots.py, dry run): GET -> {on, lead, slots, usage, upcoming, decisions}. Kids: 403
    (kids DENY). Reads only; nothing is written to Dispatcharr."""
    g = getattr(request.app.state, "dvrguard", None)
    if g is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    try:
        b = await g.snapshot()
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    return JSONResponse(b, headers={"Cache-Control": "no-store"})


async def dvr_guard_check(request):
    """POST {ch, start, end[, id]} (Unix s) -> the guard verdict {ok, shared, account, used, limit, overlaps,
    reason, channel, viewers} for that window (the schedule dialog). Kids: 403."""
    g = getattr(request.app.state, "dvrguard", None)
    if g is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    d = await _small_json(request, 1024)
    d = d if isinstance(d, dict) else {}
    ch, start, end, rid = d.get("ch"), d.get("start"), d.get("end"), d.get("id")
    if not (_posint(ch) and _posint(start) and _posint(end) and start < end <= start + 86400
            and (rid is None or _posint(rid))):
        return JSONResponse({"error": "bad body"}, status_code=400)
    try:
        v = await g.check(ch, start, end, rid)
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    return JSONResponse(_pub(v), headers={"Cache-Control": "no-store"})


def _pub(v: dict) -> dict:
    """A guard verdict without its internal ("_") keys (channel uuids)."""
    return {k: x for k, x in v.items() if not k.startswith("_")}


def _dvr_err(e):
    if isinstance(e, dvr.DvrError):
        b = {"error": e.msg} | ({"reason": e.reason} if e.reason else {})
        return JSONResponse(b, status_code=e.status, headers={"Cache-Control": "no-store"})
    logging.getLogger("zapp.dvr").warning("dvr write: %s", type(e).__name__)
    return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502, headers={"Cache-Control": "no-store"})


_NS = {"Cache-Control": "no-store"}
START_GRACE = 300  # s: dev105, a record start this far in the past is clamped to now (older = 400)
START_AHEAD = 366 * 86400  # s: dev105, latest record start (a year ahead)


async def dvr_record(request):
    """dev97 POST {ch, start?, end?, program?, kid_ok?, confirm?} (Unix s): schedule a recording. The slot guard
    predicts first (when dvrGuard is on): a conflict is NOT created but answered 409 {conflict} unless confirm=true
    (the user accepted "N recordings already at that time"). No end: now to the end of the programme on air (guide),
    else one hour. A past start is clamped to now. Kids: 403 (kids.py).
    dev98 idempotent (no confirm): a scheduled / recording row of the same channel over the window is answered as
    {item, existing: true} and nothing is created; creates run one at a time (a double click = one recording)."""
    st = request.app.state
    d, g = getattr(st, "dvr", None), getattr(st, "dvrguard", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    b = await _small_json(request, 8192)
    b = b if isinstance(b, dict) else None
    if b is None:
        return JSONResponse({"error": "bad body"}, status_code=400)
    ch, start, end, kid = b.get("ch"), b.get("start"), b.get("end"), b.get("kid_ok", False)
    pr = b.get("program")
    if not (_posint(ch) and (start is None or _posint(start)) and (end is None or _posint(end))
            and isinstance(kid, bool) and (pr is None or isinstance(pr, dict))
            and isinstance(b.get("confirm", False), bool) and isinstance(b.get("confirm_disk", False), bool)):
        return JSONResponse({"error": "bad body"}, status_code=400)
    c = await st.channels.find(ch)
    if not c:
        return JSONResponse({"error": "channel not found"}, status_code=404)
    now = int(time.time())
    # dev105: sane bounds (a far past / far future / huge start is a bad body, never a Dispatcharr 502)
    if (start is not None and not now - START_GRACE <= start <= now + START_AHEAD) or (
            end is not None and end > now + START_AHEAD + 86400):
        return JSONResponse({"error": "bad start"}, status_code=400)
    start = max(start or now, now)
    prog = dvr.clean_program(pr)
    if prog and not prog.get("description") and prog.get("start_time"):
        prog = await _fill_desc(st, ch, prog)  # dev107: the guide body has no descriptions any more
    if end is None:
        gd = getattr(st, "guide", None)
        p = None
        if gd is not None:
            try:
                p = await gd.now_prog(ch, now)
            except Exception:
                p = None
        if p:
            end = dvr._ts(p["end"])
            prog = prog or dvr.clean_program({"title": p.get("title"), "description": p.get("description"),
                                              "start_time": p.get("start"), "end_time": p.get("end")})
        end = end or now + 3600
    if end <= now:
        return JSONResponse({"error": "programme already ended"}, status_code=400)
    if not start < end <= start + 86400:
        return JSONResponse({"error": "bad body"}, status_code=400)
    if prog and "tvg_id" not in prog:
        t = await _gid(st, c)  # dev133: the linked EPG entry's tvg_id (Dispatcharr's dedupe key), else the channel's
        if t:
            prog["tvg_id"] = t[:200]
    async with d.clock:  # dev98: creates in a row (two clicks in flight = one recording)
        return await _dvr_create(st, d, g, b, ch, start, end, prog, kid)


async def _dvr_create(st, d, g, b, ch, start, end, prog, kid):
    if b.get("confirm") is not True:
        # dev98 idempotent: this channel already records / will record this window -> that row, no duplicate
        try:
            ex = await d.active_overlap(ch, start, end)
        except Exception:
            ex = None  # list down: Dispatcharr decides
        if ex is not None:
            return JSONResponse({"item": ex, "existing": True, "conflict": False}, headers=_NS)
    low = await _disk_low(d, b)  # dev104: below dvrMinFreeGb = 409 disk_low unless confirm_disk
    if low is not None:
        return low
    v = None
    if g is not None and g.on():
        try:
            v = await g.check(ch, start, end)
        except Exception as e:  # guard inputs down: Dispatcharr decides (the create says if it is down)
            logging.getLogger("zapp.dvr").warning("dvr record check: %s", type(e).__name__)
        if v is not None and not v["ok"] and b.get("confirm") is not True:
            cf = {k: v.get(k) for k in ("account", "used", "limit", "overlaps", "reason", "viewers")}
            return JSONResponse({"error": "slot conflict", "conflict": cf}, status_code=409, headers=_NS)
    try:
        row = await d.create(ch, start, end, prog, kid)
    except Exception as e:
        return _dvr_err(e)
    if g is not None:
        g.poke()
    return JSONResponse({"item": row, "existing": False, "conflict": bool(v is not None and not v["ok"])}, headers=_NS)


async def _disk_low(d, b):
    """dev104 disk guard: a JSONResponse 409 {error: disk_low, free_gb, min_gb, message} when the disk is below
    dvrMinFreeGb and the body has no confirm_disk=true, else None. Running recordings are never touched."""
    try:
        r = await d.disk_refuse(isinstance(b, dict) and b.get("confirm_disk") is True)
    except Exception as e:  # disk read failed oddly: never block on it
        logging.getLogger("zapp.dvr").warning("dvr disk check: %s", type(e).__name__)
        return None
    if r is None:
        return None
    logging.getLogger("zapp.dvr").info("dvr: refused, %s GB free (minimum %s GB)", r["free_gb"], r["min_gb"])
    return JSONResponse(r, status_code=409, headers=_NS)


async def _dvr_write(request, fn):
    st = request.app.state
    d, g = getattr(st, "dvr", None), getattr(st, "dvrguard", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    rid = request.path_params["rid"]
    if not _posint(rid):
        return JSONResponse({"error": "bad id"}, status_code=400)
    try:
        out = await fn(d, rid)
    except Exception as e:
        return _dvr_err(e)
    if g is not None:
        if request.method == "DELETE" or request.url.path.endswith("/stop"):
            g.forget(rid)  # its ask / held slot go with it
        g.poke()
    return JSONResponse(out if isinstance(out, dict) else {"ok": True}, headers=_NS)


async def dvr_stop(request):
    """dev97 POST: stop a running recording early (file kept). 404 / 409 (already finished) pass through."""
    return await _dvr_write(request, lambda d, rid: d.stop(rid))


async def dvr_extend(request):
    """dev97 POST {extra_minutes} (int, clamped 1..240): a running recording ends later (no interruption)."""
    b = await _small_json(request, 256)
    m = b.get("extra_minutes") if isinstance(b, dict) else None
    if not (isinstance(m, int) and not isinstance(m, bool)) or not isinstance(b.get("confirm_disk", False), bool):
        return JSONResponse({"error": "bad body"}, status_code=400)
    m = min(240, max(1, m))
    d = getattr(request.app.state, "dvr", None)
    if d is not None and _posint(request.path_params["rid"]):
        low = await _disk_low(d, b)  # dev104: an extend adds disk use too (the recording itself goes on)
        if low is not None:
            return low
    return await _dvr_write(request, lambda d, rid: d.extend(rid, m))


async def dvr_delete(request):
    """dev97 DELETE: cancel a scheduled recording or delete a finished one (Dispatcharr removes its file).
    dev99: its playback goes too (remux job + tmpfs segments, live playlist memo, resume spots)."""
    st = request.app.state

    async def go(d, rid):
        await d.delete(rid)
        await _rec_drop(st, rid)

    return await _dvr_write(request, go)


async def _rec_drop(st, rid):
    rv, rl, pb = getattr(st, "recvod", None), getattr(st, "reclive", None), getattr(st, "playback", None)
    try:
        if rv is not None:
            await rv.forget(dvrplay.key(rid))
        if rl is not None:
            rl.forget(rid)
        if pb is not None:
            await asyncio.to_thread(pb.drop_rec, rid)
    except Exception as e:  # the recording is gone already: never fail the delete on cleanup
        logging.getLogger("zapp.dvr").warning("recording %s cleanup: %s", rid, type(e).__name__)


# ---------- dev103 DVR: series rules (Dispatcharr's EPG title rules; dvr.py) ----------
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def _rule_title(v):
    """A rule title: a string, control characters out, spaces squeezed, 1..200 chars, else None."""
    if not isinstance(v, str):
        return None
    v = " ".join(_CTRL.sub(" ", v).split())[:200]
    return v or None


async def _rule_scope(st, b):
    """Body {ch?, tvg_id?} -> (ch, tvg_id, channel row) or a JSONResponse. A channel pins the rule to itself and to
    its guide id (tvg_id): without one Dispatcharr would match the title on every channel's guide."""
    ch, tvg = b.get("ch"), b.get("tvg_id")
    if ch is not None:
        if not _posint(ch):
            return JSONResponse({"error": "bad body"}, status_code=400)
        c = await st.channels.find(ch)
        if not c:
            return JSONResponse({"error": "channel not found"}, status_code=404)
        t = await _gid(st, c)  # dev133: linked EPG entry's tvg_id first (most channels have a blank own tvg_id)
        if not t:
            return JSONResponse({"error": "channel has no guide id"}, status_code=400)
        return ch, t[:200], c
    if tvg is not None and not (isinstance(tvg, str) and len(tvg) <= 200):
        return JSONResponse({"error": "bad body"}, status_code=400)
    return None, (tvg or "").strip(), None


CONTAINS_MIN = 4  # chars: a "contains" rule pinned to a channel / guide id
CONTAINS_WIDE = 8  # chars: a "contains" rule on every channel's guide (a tiny one would book a huge number)


def _rule_short(title, tm, ch, tvg):
    """A JSONResponse when a "contains" title is too short for its scope, else None."""
    if tm != "contains":
        return None
    need = CONTAINS_MIN if (ch is not None or tvg) else CONTAINS_WIDE
    if len(title) >= need:
        return None
    return JSONResponse({"error": f"title too short: {need}+ characters for a contains rule", "code": "short",
                         "min": need}, status_code=400, headers=_NS)


def _rule_modes(b):
    tm, mode = b.get("title_mode", "exact"), b.get("mode", "new")
    if tm not in dvr.TITLE_MODES or mode not in dvr.MODES:
        return None
    return tm, mode


async def _gid(st, c) -> str:
    """dev133: a channel's guide id (Guide.agid: linked EPG entry's tvg_id, else its own); own tvg_id without a guide."""
    g = getattr(st, "guide", None)
    if g is not None and hasattr(g, "agid"):
        return await g.agid(c)
    t = c.get("tvg_id")
    return t.strip() if isinstance(t, str) else ""


def _chan_rows(st):
    g = getattr(st, "guide", None)
    gid = g.gid if g is not None and hasattr(g, "gid") else (lambda c: c.get("tvg_id"))
    ch = getattr(st, "channels", None)
    rows = {**(getattr(ch, "outside", None) or {}), **(getattr(ch, "by_id", None) or {})}  # 1.1: rules keep names
    return {cid: {"name": c.get("name"), "tvg_id": gid(c)} for cid, c in rows.items()}


async def dvr_rules(request):
    """GET: the series rules {rules: [{id, title, title_mode, mode, ch, tvg_id, desc, channel, upcoming, recorded}]}
    (cached 10 s like the list). POST {title, title_mode exact|contains, mode new|all, ch? | tvg_id?}: create (same
    title + mode + scope = that rule, existing true), then Dispatcharr evaluates (rows made at once). Kids: 403."""
    st = request.app.state
    d = getattr(st, "dvr", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    if request.method == "GET":
        try:
            rs = await d.rules(_chan_rows(st))
        except Exception:
            return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
        return JSONResponse({"rules": rs}, headers=_NS)
    b = await _small_json(request, 2048)
    b = b if isinstance(b, dict) else {}
    title, md = _rule_title(b.get("title")), _rule_modes(b)
    if title is None or md is None or not isinstance(b.get("confirm_disk", False), bool):
        return JSONResponse({"error": "bad body"}, status_code=400)
    sc = await _rule_scope(st, b)
    if isinstance(sc, Response):
        return sc
    short = _rule_short(title, md[0], sc[0], sc[1])
    if short is not None:
        return short
    low = await _disk_low(d, b)  # dev104: a new rule books recordings at once
    if low is not None:
        return low
    try:
        out = await d.rule_create(title, md[0], md[1], sc[0], sc[1])
    except Exception as e:
        return _dvr_err(e)
    g = getattr(st, "dvrguard", None)
    if g is not None:
        g.poke()  # new rows: the T-90 watchdog plans them now
    out["rule"] = {**out["rule"], "channel": _str_name(sc[2])}
    return JSONResponse(out, headers=_NS)


def _str_name(c):
    return str((c or {}).get("name") or "")[:120]


async def dvr_rule_preview(request):
    """POST {title?, title_mode, mode, ch? | tvg_id?} -> {title, count, more, next: [{title, sub, start, end, new}] (3),
    epg, channel}. No title + ch: the programme on air now on that channel (the live player's Record series)."""
    st = request.app.state
    d = getattr(st, "dvr", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    b = await _small_json(request, 2048)
    b = b if isinstance(b, dict) else {}
    md = _rule_modes(b)
    title = _rule_title(b.get("title")) if b.get("title") is not None else None
    if md is None or (b.get("title") is not None and title is None):
        return JSONResponse({"error": "bad body"}, status_code=400)
    sc = await _rule_scope(st, b)
    if isinstance(sc, Response):
        return sc
    if title is None:
        gd = getattr(st, "guide", None)
        p = None
        if sc[0] is not None and gd is not None:
            try:
                p = await gd.now_prog(sc[0], int(time.time()))
            except Exception:
                p = None
        title = _rule_title((p or {}).get("title"))
        if title is None:
            return JSONResponse({"error": "no programme title", "title": ""}, status_code=404, headers=_NS)
    try:
        out = await d.rule_preview(title, md[0], md[1], sc[1])
    except Exception as e:
        return _dvr_err(e)
    return JSONResponse({"title": title, "channel": _str_name(sc[2]), **out}, headers=_NS)


async def dvr_rule_evaluate(request):
    """POST {}: Dispatcharr evaluates every rule now (it also does after each EPG refresh) -> {scheduled}."""
    st = request.app.state
    d = getattr(st, "dvr", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    try:
        n = await d.rule_evaluate()
        await d._done()
    except Exception as e:
        return _dvr_err(e)
    g = getattr(st, "dvrguard", None)
    if g is not None:
        g.poke()
    return JSONResponse({"scheduled": n}, headers=_NS)


_RULE_ID = re.compile(r"^[0-9a-f]{12}$")


async def dvr_rule_delete(request):
    """DELETE /api/dvr/rules/{id}?upcoming=1 (default) | 0: remove the rule; upcoming=1 its scheduled rows go too,
    0 they stay. Hand recordings of the same title always stay; running / finished ones are never touched.
    -> {removed, kept, lost}."""
    st = request.app.state
    d = getattr(st, "dvr", None)
    if d is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    rid = request.path_params["rid"]
    up = request.query_params.get("upcoming", "1")
    if not _RULE_ID.match(rid) or up not in ("0", "1"):
        return JSONResponse({"error": "bad id"}, status_code=400)
    try:
        out = await d.rule_delete(rid, up == "1")
    except Exception as e:
        return _dvr_err(e)
    g = getattr(st, "dvrguard", None)
    if g is not None:
        g.poke()
    return JSONResponse(out, headers=_NS)


# ---------- dev99 DVR playback (dvrplay.py): recordings in the VOD player ----------
REC_WHY = {"notyet": "recording has not started yet", "failed": "recording failed: nothing to play",
           "nofile": "recording has no file to play", "gone": "recording not found",
           "kids": "not available on this profile"}


def _rec_no(reason, code=409):
    return JSONResponse({"error": REC_WHY.get(reason, reason), "reason": reason}, status_code=code, headers=_NS)


async def _rec_for(request):
    """(row, None) or (None, refusal). A kid profile plays only rows an adult marked kid OK (as the list)."""
    st = request.app.state
    d = getattr(st, "dvr", None)
    if d is None or getattr(st, "recvod", None) is None:
        return None, JSONResponse({"error": "dvr unavailable"}, status_code=503, headers=_NS)
    rid = request.path_params["rid"]
    if not _posint(rid):
        return None, JSONResponse({"error": "bad id"}, status_code=400, headers=_NS)
    try:
        row = await d.get(rid)
    except Exception:
        return None, JSONResponse({"error": "dispatcharr unavailable"}, status_code=502, headers=_NS)
    k = getattr(st, "kids", None)
    kid = k is not None and k.is_kid(_pid(request))
    if row is not None and kid and not row["kid_ok"]:
        return None, _rec_no("kids", 403)
    if row is None:
        return None, _rec_no("gone", 404)
    return row, None


def _rec_how(row) -> str:
    """live (in progress: Dispatcharr's HLS) | file (finished MKV via the VOD pipeline) | a refusal reason."""
    s = row["status"]
    if s == "recording":
        return "live"
    if s in dvr.FINISHED and row.get("play"):
        return "file"
    return "notyet" if s == "scheduled" else "failed" if s == "failed" else "nofile"


REC_PUB = ("id", "ch", "title", "sub", "start", "end", "status", "poster", "progress", "kid_ok")


async def _rec_file_info(request, row):
    """Probe of the finished file (RecVod, memo per file size). None: no MKV (yet) at Dispatcharr."""
    try:
        return await request.app.state.recvod.info(dvrplay.key(row["id"]), v=_vid(request))
    except UpstreamDown:
        raise
    except Exception as e:
        _log.info("recording %s: no file to probe (%s)", row["id"], type(e).__name__)
        return None


async def dvr_info(request):
    """GET: the player's info for one recording: the probe of a finished file (auto remux / transcode, tracks) or,
    in progress, {live: true, auto: "live"}; plus rec (public row fields) and resume. Refusals 409 {reason}."""
    row, err = await _rec_for(request)
    if err is not None:
        return err
    how = _rec_how(row)
    if how not in ("live", "file"):
        return _rec_no(how)
    st = request.app.state
    info = None
    if how == "file":
        try:
            info = await _rec_file_info(request, row)
        except UpstreamDown as e:
            return _held(e)
        if info is None:
            # stopped a moment ago: Dispatcharr is still turning its HLS into the MKV (the HLS plays meanwhile)
            try:
                has = await st.reclive.playlist(row["id"], True) is not None
            except Exception:
                return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502, headers=_NS)
            if not has:
                return _rec_no("nofile")
            how = "live"
        else:
            info = {k: v for k, v in info.items() if k not in ("rsize", "acct")}
    if how == "live":
        now = time.time()
        s, e = row.get("start") or now, row.get("end") or now
        rec = row["status"] == "recording"
        info = {"auto": "live", "duration": round(max(0.0, (min(now, e) if rec else e) - s), 1),
                "tracks": {"audio": [], "subs": []}, "video": None, "audio": None, "format": "hls",
                "ended": not rec}
    info.update(id=row["id"], name=dvrplay.title_of(row), live=how == "live",
                rec={k: row.get(k) for k in REC_PUB})
    res = await asyncio.to_thread(st.playback.resume_of, "rec", row["id"], _pid(request))
    if res:
        info["resume"] = res
    return JSONResponse(info, headers={"Cache-Control": "no-cache"})


def _m3u8(request, pl, mode):
    dt = devices.dt_of(request)
    return Response(devices.tag_playlist(pl, dt) if dt else pl, media_type="application/vnd.apple.mpegurl",
                    headers={"Cache-Control": "no-cache", "X-Zapp-Mode": mode})


async def dvr_play(request):
    """GET ?mode=auto|live|remux|transcode&v=&a=&t=: the HLS playlist. Finished: Zapp's VOD playlist (remux /
    transcode job on the VOD tmpfs, warm start at t). In progress (or live asked): Dispatcharr's event playlist,
    rewritten to Zapp's segment route (no host, no token). 404 {reason: done}: that HLS is gone (finished): ask /info
    again."""
    row, err = await _rec_for(request)
    if err is not None:
        return err
    mode = request.query_params.get("mode", "auto")
    if mode not in MODES and mode not in ("auto", "live"):
        raise HTTPException(400)
    try:
        a = _aidx(request, MAX_AUDIO) or 0
    except ValueError:
        raise HTTPException(400)
    how = _rec_how(row)
    if how not in ("live", "file"):
        return _rec_no(how)
    st, v, k = request.app.state, _vid(request), dvrplay.key(row["id"])
    if how == "file" and mode != "live":
        try:
            info = await _rec_file_info(request, row)
        except UpstreamDown as e:
            return _held(e)
        if info is not None:
            if mode in ("auto", "direct"):
                mode = "remux" if info["auto"] == "direct" else info["auto"]  # an MKV never plays direct
            if a >= len((info.get("tracks") or {}).get("audio") or ()):
                a = 0
            rv = st.recvod
            rv.touch(k, v)
            rl = getattr(st, "reclive", None)
            if rl is not None:
                rl.forget(row["id"])  # dev105: the live stage of this recording is over (locks / audio flag pruned)
            try:
                await rv.hls_start(k, mode, info, warm_seg(request.query_params.get("t")), a, v)
            except Overloaded as e:
                return _overloaded(e)
            except UpstreamDown as e:
                return _held(e)
            except Exception:
                _log.warning("recording %s hls start %s failed", row["id"], mode, exc_info=True)
                return JSONResponse({"error": "stream start failed"}, status_code=502, headers=_NS)
            return _m3u8(request, rv.playlist(info, mode, a, v), mode)
    try:
        pl = await st.reclive.playlist(row["id"], row["status"] != "recording", f"?v={v}" if v else "")
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502, headers=_NS)
    if pl is None:
        return JSONResponse({"error": "recording finished", "reason": "done"}, status_code=404, headers=_NS)
    return _m3u8(request, pl, "live")


async def dvr_live_seg(request):
    """One segment of an in-progress recording (Dispatcharr's HLS through Zapp; audio fixed to AAC if needed)."""
    row, err = await _rec_for(request)
    if err is not None:
        return err
    try:
        data = await request.app.state.reclive.segment(row["id"], request.path_params["name"])
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502, headers=_NS)
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type="video/mp2t", headers={"Cache-Control": "no-cache"})


async def dvr_segment(request):
    """One HLS segment of a finished recording's remux / transcode job (RecVod: same rules as vod_segment)."""
    mode = request.path_params["mode"]
    if mode not in ("remux", "transcode"):
        raise HTTPException(404)
    row, err = await _rec_for(request)
    if err is not None:
        return err
    try:
        a = _aidx(request, MAX_AUDIO) or 0
    except ValueError:
        raise HTTPException(400)
    try:
        f = await request.app.state.recvod.segment(dvrplay.key(row["id"]), mode, request.path_params["seq"], a,
                                                   _vid(request))
    except Overloaded as e:
        return _overloaded(e)
    except UpstreamDown as e:
        return _held(e)
    except Exception:
        f = None
    if f is None:
        raise HTTPException(404)
    try:
        data = await asyncio.to_thread(f.read_bytes)
    except OSError:
        raise HTTPException(404)
    return Response(data, media_type="video/mp2t", headers={"Cache-Control": "no-cache"})


async def dvr_subs(request):
    row, err = await _rec_for(request)
    if err is not None:
        return err
    o = request.query_params.get("o", "0")
    r = await request.app.state.recvod.subs(dvrplay.key(row["id"]), request.path_params["n"],
                                            int(o) if o.isdigit() else 0, request.query_params.get("j", ""),
                                            _vid(request))
    return JSONResponse(r, headers=_NS)


async def dvr_release(request):
    """POST: the player left (stops its file read + remux job now; the idle reaper would in 60 s)."""
    rv = getattr(request.app.state, "recvod", None)
    rid = request.path_params["rid"]
    k = getattr(request.app.state, "kids", None)
    if k is not None and k.is_kid(_pid(request)):  # a kid profile: only a row it may play (as info / play)
        _, err = await _rec_for(request)
        if err is not None:
            return err
    if rv is not None and _posint(rid):
        await rv.release(dvrplay.key(rid), _vid(request))
    return Response(status_code=204)


async def dvr_resume(request):
    """POST {pos, dur} (s): the recording's resume spot for this profile (resume table, kind 'rec'). 204."""
    row, err = await _rec_for(request)
    if err is not None:
        return err
    d = await _small_json(request, RESUME_MAX)
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x == x  # noqa: E731
    if not (isinstance(d, dict) and num(d.get("pos")) and num(d.get("dur")) and 0 < d["dur"] <= 2 * 86400
            and 0 <= d["pos"] <= d["dur"] * 1.05):
        return JSONResponse({"error": "bad report"}, status_code=400)
    await asyncio.to_thread(request.app.state.playback.report, "rec", row["id"], None,
                            float(min(d["pos"], d["dur"])), float(d["dur"]), _pid(request))
    return Response(status_code=204)


async def dvr_kid(request):
    """dev97 PATCH {kid_ok: bool}: custom_properties.zapp.kid_ok, other keys kept (read-modify-write)."""
    b = await _small_json(request, 256)
    k = b.get("kid_ok") if isinstance(b, dict) else None
    if not isinstance(k, bool):
        return JSONResponse({"error": "bad body"}, status_code=400)

    async def go(d, rid):
        return {"item": await d.tag(rid, kid=True, kid_ok=k)}

    return await _dvr_write(request, go)


async def dvr_asks(request):
    """dev97 GET: pending slot asks [{rec, title, channel, account, victim_channel, victims, expires, left}]. Memory
    only (no Dispatcharr call): players poll it only near a scheduled start. Kids: 403."""
    g = getattr(request.app.state, "dvrguard", None)
    if g is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    return JSONResponse({"asks": g.asks_list()}, headers=_NS)


async def dvr_ask(request):
    """dev97 POST {answer: allow|skip, ch?}: a viewer's answer to a slot ask. allow stops that viewer's live job
    (ch = the channel this player shows); skip defers the recording. 404 = no such ask (answered or ran out)."""
    g = getattr(request.app.state, "dvrguard", None)
    if g is None:
        return JSONResponse({"error": "dvr unavailable"}, status_code=503)
    b = await _small_json(request, 256)
    a = b.get("answer") if isinstance(b, dict) else None
    ch = b.get("ch") if isinstance(b, dict) else None
    if a not in ("allow", "skip") or not (ch is None or _posint(ch)):
        return JSONResponse({"error": "bad body"}, status_code=400)
    # only the viewer the ask would stop (its player's viewer id v), or the main profile / an admin, answers
    if not (_pid(request) == DEFAULT or reports.admin(request)) and not g.may_answer(
            request.path_params["rid"], ok_viewer(b.get("v") if isinstance(b.get("v"), str) else None)):
        return JSONResponse({"error": "not your stream", "code": "viewer"}, status_code=403, headers=_NS)
    try:
        r = await g.answer(request.path_params["rid"], a, ch)
    except Exception as e:
        return _dvr_err(e)
    if r is None:
        return JSONResponse({"error": "no such question"}, status_code=404, headers=_NS)
    return JSONResponse(r, headers=_NS)


_kid_only = {}  # pid -> (channel view, frozenset of its channel ids as str)


async def _guide_only(request):
    """A kid profile's channel ids (the guide shows only those, EPG text included); None = everything."""
    st = request.app.state
    pid = _pid(request)
    k = getattr(st, "kids", None)
    if k is None or k.allow.get(pid) is None:
        return None
    view = st.hidden.view(await st.channels.get(), pid)
    hit = _kid_only.get(pid)
    if not hit or hit[0] is not view:
        if len(_kid_only) > 50:
            _kid_only.clear()
        hit = _kid_only[pid] = (view, frozenset(str(c["id"]) for c in view["channels"]))
    return hit[1]


def _dvr_marks(request, lo=None, hi=None):
    """(json, etag tag) of the DVR markers for the guide window lo..hi, None for kid profiles or when the DVR list is
    not usable. From the cached list only (dvr.py memo per list + window): no call, no per-cell work."""
    d = getattr(request.app.state, "dvr", None)
    if d is None:
        return None
    k = getattr(request.app.state, "kids", None)
    if k is not None and k.is_kid(_pid(request)):
        return None
    return d.marks(lo, hi)


def _win_s(win, hours):
    """The guide window in Unix s (minute steps, so the marker memo holds within a minute)."""
    if win:
        return tuple(int(dt.datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp()) for x in win)
    now = int(time.time()) // 60 * 60
    return now - 3600, now + hours * 3600 + 60


async def _fill_desc(st, ch, prog):
    """dev107: a guide programme's description from the guide data in memory (the grid body carries none)."""
    gd = getattr(st, "guide", None)
    t = dvr._ts(prog["start_time"])
    if gd is None or t is None:
        return prog
    try:
        at = guide_mod._iso(dt.datetime.fromtimestamp(t, dt.timezone.utc))
        d = (await gd.descs(str(ch), at)).get(at)
    except Exception:
        d = None
    if d:
        prog = {**prog, "description": d[: dvr.PROG_KEYS["description"]]}
    return prog


async def guide_desc(request):
    """dev107: ?ch=<id>&at=<programme start, guide ISO>: {"d": {start: description}} for that channel's programmes
    in the guide data holding it (memory only, no Dispatcharr call). Kid profiles: their channels only."""
    q = request.query_params
    ch, at = q.get("ch", ""), q.get("at", "")
    if not ch.isdigit() or len(ch) > 12 or not 10 <= len(at) <= 40:
        return JSONResponse({"error": "bad query"}, status_code=400)
    try:
        only = await _guide_only(request)
        d = await request.app.state.guide.descs(ch, at, only)
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    return JSONResponse({"d": d}, headers={"Cache-Control": "private, max-age=300"})


async def guide(request):
    """?hours=N (1..26): now-1 h..now+N h (first paint, Today). ?start=<UTC ISO>&hours=N: one local day
    (day pills), guide.chunk_window rules; 400 when outside them."""
    q = request.query_params
    try:
        hours = min(guide_mod.MAX_H, max(1, int(q.get("hours", 12))))
    except ValueError:
        hours = 12
    win = None
    if q.get("start"):
        try:
            win = guide_mod.chunk_window(q["start"], q.get("hours", ""), dt.datetime.now(dt.timezone.utc))
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
    try:
        only = await _guide_only(request)
        g = request.app.state.guide
        b = await (g.range_body(*win, only) if win else g.body(hours, only))
        mk = _dvr_marks(request, *_win_s(win, hours))
        if mk is not None:  # dev97: DVR markers beside the body (header), the body itself untouched
            h, tag = {"X-Zapp-Dvr": mk[0]}, mk[1]
            d = request.app.state.dvr
            d.rules_warm()  # dev103: series rules memo read again in the background (at most once a minute)
            rk = d.rule_marks()
            if rk is not None:  # dev103: the guide menu's Record series / Stop recording series
                h["X-Zapp-Dvr-Rules"] = rk[0]
                if rk[2]:  # dev105: cut to fit (~4 KB headers): the UI reads the whole list once per tag
                    h["X-Zapp-Dvr-Rules-More"] = rk[2]
                tag = f"{tag}{rk[1]}"
            return b.response(request, extra=h, tag=tag)
        return b.response(request)
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)


async def favourites(request):
    """The active profile's favourite channel ids, in order (default profile: the Dispatcharr-synced list)."""
    pid = _pid(request)
    if pid == DEFAULT:
        ids = request.app.state.sync.local()
    else:
        ids = [r[0] for r in request.app.state.db.execute(
            "SELECT channel_id FROM favourites WHERE profile_id = ? ORDER BY pos, channel_id", (pid,))]
    on = _in_profile(request.app.state)
    if on is not None:  # 1.1: only channels of the picked channel profile (the stored list stays whole)
        ids = [i for i in ids if i in on]
    return JSONResponse(ids, headers={"Cache-Control": "no-store"})


def _in_profile(st):
    """1.1: channels.by_id while Settings channelProfile picks a Dispatcharr profile and the list is loaded, else
    None (no filter: "all", or nothing to check against yet)."""
    ch = getattr(st, "channels", None)
    if ch is None or type(getattr(ch, "profile", "all")) is not int or not ch.by_id:
        return None
    return ch.by_id


async def favourite(request):
    """Star toggle: SQLite first (instant); for the default profile the Dispatcharr push follows in the background."""
    conn = request.app.state.db
    cid = request.path_params["cid"]
    pid = _pid(request)
    if request.method == "PUT":
        conn.execute("INSERT OR IGNORE INTO favourites (profile_id, channel_id, pos) "
                     "VALUES (?, ?, (SELECT COALESCE(MAX(pos), -1) + 1 FROM favourites WHERE profile_id = ?))",
                     (pid, cid, pid))
    else:
        conn.execute("DELETE FROM favourites WHERE profile_id = ? AND channel_id = ?", (pid, cid))
    conn.commit()
    if pid == DEFAULT:  # Dispatcharr sync is the default profile's list only
        request.app.state.sync.changed()
    return Response(status_code=204)


async def sync_status(request):
    """GET: sync status (favourites sync + the Dispatcharr change watch under "dw"; in memory, cheap: the
    indicator polls it). POST: pull now (merge + push if needed) and look for Dispatcharr changes, then status.
    The browser calls POST on load, on focus after 5 min and on the indicator's click."""
    s, w = request.app.state.sync, request.app.state.dwatch
    if request.method == "POST":
        st, _ = await asyncio.gather(s.pull(), w.run_once())
    else:
        st = s.status()
    out = {**st, "dw": w.status()}
    n = reports.rep_of(request)  # dev139: open problem reports, admin web sessions only (an int in memory)
    if n is not None:
        out["rep"] = n
    g = getattr(request.app.state, "dvrguard", None)
    if g is not None and g.asks:  # a slot ask is up: its tag tells players away from the guide to read the asks
        k = getattr(request.app.state, "kids", None)
        tag = 0 if k is not None and k.is_kid(_pid(request)) else g.ask_tag()
        if tag:
            out["ask"] = tag
    sp = sports.sync_sp(request)  # dev140: Live now / score chips tag (memory; ?sp=1 = a sports view is open)
    if sp is not None:
        out["sp"] = sp
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


async def reminders(request):
    """Default profile's EPG reminders, shared by its browsers / TVs and synced two-way with Dispatcharr App Data
    (AerioTV categories.reminders; sync.py). GET -> {"rows": [[ch, start, end, title, name]], "rev"} (Unix s).
    POST {"add": [rows], "del": ["ch:start"]} -> same answer. Other profiles: 404 (their reminders stay in the
    browser)."""
    from .sync import rem_row
    s = request.app.state.sync
    if _pid(request) != DEFAULT:
        return JSONResponse({"error": "default profile only"}, status_code=404)
    if request.method == "POST":
        d = await _small_json(request, 64 * 1024)
        add, dele = (d.get("add", []), d.get("del", [])) if isinstance(d, dict) else (None, None)
        if not (isinstance(add, list) and isinstance(dele, list) and len(add) <= 200 and len(dele) <= 200
                and all(isinstance(k, str) and len(k) < 40 for k in dele)):
            return JSONResponse({"error": "bad body"}, status_code=400)
        now = time.time()
        rows = [r for r in (rem_row(x, now) for x in add) if r is not None]
        off = await _rem_off(request.app.state)
        if off:  # guide times (shifted) -> source times: stored + synced to AerioTV as Dispatcharr has them
            rows = [_rem_shift(r, -off.get(str(r[0]), 0)) for r in rows]
            dele = [_key_shift(k, off) for k in dele]
        s.edit_rems(rows, dele)
        s.changed()  # Dispatcharr push, debounced (no-op when sync is off)
    off = await _rem_off(request.app.state)
    rows = s.rems()
    on = _in_profile(request.app.state)
    if on is not None:  # 1.1: reminders of channels outside the channel profile stay stored (and synced), unshown
        rows = [r for r in rows if r[0] in on]
    if off:  # source times -> the guide's shifted times (offset changes apply to old reminders too)
        rows = [_rem_shift(r, off.get(str(r[0]), 0)) for r in rows]
    return JSONResponse({"rows": rows, "rev": s.rem_rev}, headers={"Cache-Control": "no-store"})


async def _rem_off(st):
    """{channel id str: minutes} of channels with an EPG offset ({} when none or no guide)."""
    g = getattr(st, "guide", None)
    if g is None or not g.offsets:
        return {}
    try:
        return await g.chan_off()
    except Exception:
        return {}


def _rem_shift(r, m):
    return [r[0], r[1] + m * 60, r[2] + m * 60, *r[3:]] if m else r


def _key_shift(k, off):
    """"ch:start" (guide time) -> the stored key (source time)."""
    ch, _, st = k.partition(":")
    m = off.get(ch, 0)
    return f"{ch}:{int(st) - m * 60}" if m and st.isdigit() else k


async def sync_mode(request):
    """PUT {"mode": "auto"|"1"|"5"|"15"|"60"|"off"}: how often Zapp looks for Dispatcharr changes (minutes; auto =
    every few seconds). Admins on the web, and paired TVs (their Settings). Answers like GET /api/sync."""
    d = await _small_json(request, 128)
    if not (isinstance(d, dict) and request.app.state.dwatch.set_mode(d.get("mode"))):
        return JSONResponse({"error": "bad mode"}, status_code=400)
    return JSONResponse({**request.app.state.sync.status(), "dw": request.app.state.dwatch.status()},
                        headers={"Cache-Control": "no-store"})


async def sync_parts(request):
    """Settings sync panel (dev77; one lazy call when it opens, never polled elsewhere). GET: per part (channels,
    EPG, App Data, accounts, movies, series) last checked / last changed, remap counts, pending titles. POST:
    "Sync now" = dwatch.sync(now=True) (the same entry as Rebuild index: fast parts now, slow parts due now),
    then the same answer (the slow parts finish in the background; the panel asks again)."""
    w = request.app.state.dwatch
    if request.method == "POST":
        await w.sync(now=True)
    return JSONResponse(await db.run(_parts, request.app.state), headers={"Cache-Control": "no-store"})


def _parts(st):
    return st.dwatch.parts(db.reader(st.db))  # read pool connection (two small counts off the loop)


REMAP_MAX = 500  # ids per kind in one POST /api/vod/remap


async def vod_remap(request):
    """POST {"movie": [ids], "series": [ids], "episode": [ids]} -> {kind: {"old": new}} for the ids Dispatcharr
    made again (vod_remap walk). The web asks only when the status says ids moved after its last look (dw.vod.mvat)
    and it keeps ids of its own (lastEp in localStorage): zero requests otherwise."""
    d = await _small_json(request, 64 * 1024)
    if not isinstance(d, dict):
        return JSONResponse({"error": "bad body"}, status_code=400)
    out = {}
    conn = request.app.state.db
    for k in ("movie", "series", "episode"):
        ids = d.get(k) or []
        if not isinstance(ids, list) or len(ids) > REMAP_MAX or not all(type(i) is int for i in ids):
            return JSONResponse({"error": "bad ids"}, status_code=400)
        m = {}
        for i in set(ids):
            n = remap.resolve(conn, k, i)
            if n is not None and n != i:
                m[str(i)] = n
        out[k] = m
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


async def _channel(request):
    ch = await request.app.state.channels.find(request.path_params["cid"])
    if not ch:
        raise HTTPException(404)
    k = getattr(request.app.state, "kids", None)
    if k is not None and not k.live_ok(_pid(request), ch.get("group_id"), ch.get("adult", False)):
        raise HTTPException(403)  # kid profile: channel outside its groups, or flagged adult
    return ch


def _vid(request):
    v = request.query_params.get("v", "")
    return v[:64] if v.isalnum() else None


def _aidx(request, hi):
    """?a= audio track index: int 0..hi, None when absent, ValueError when bad."""
    a = request.query_params.get("a")
    if a is None:
        return None
    if not a.isdigit() or int(a) > hi:
        raise ValueError(a)
    return int(a)


async def live_playlist(request):
    ch = await _channel(request)
    try:
        a = _aidx(request, 15)
    except ValueError:
        a = None
    al = request.query_params.get("al", "")
    al = al if zsettings._LANG.fullmatch(al) else ""
    s = request.query_params.get("s", "")
    s = s[:32] if s.isalnum() else ""
    g = getattr(request.app.state, "dvrguard", None)
    if g is not None and ch["uuid"] not in request.app.state.live.jobs:  # cold start only: joining costs no slot
        try:
            rb = await asyncio.wait_for(g.blocker(ch["id"], _vid(request)), 2)
        except Exception:
            rb = None  # guard inputs slow / down: unchanged behaviour
        if rb:
            tt = _rec_title(request, rb)
            t = tt or "?"
            return JSONResponse({"reason": "recording", "rec": rb["rec"], "title": tt,
                                 "error": f"Slot used by recording {t}", "detail": ""}, status_code=503,
                                headers={"Cache-Control": "no-store", "Retry-After": "30"})
    vc = getattr(getattr(request.app.state, "vod", None), "vcache", None)
    if vc is not None and ch["uuid"] not in request.app.state.live.jobs:
        await vc.preempt("live TV starts")  # before the channel opens its slot
    body, why = await request.app.state.live.playlist(ch["uuid"], _vid(request), ch["name"], a, al, s)
    if body is None:
        if why.get("reason") in ("limit", "cooldown"):  # nothing started upstream: no play log row either
            return JSONResponse(why, status_code=503, headers={"Cache-Control": "no-store",
                                                               "Retry-After": str(why.get("retry") or 30)})
        request.app.state.stats.note("l:" + ch["uuid"], _pid(request))
        return JSONResponse(why, status_code=502, headers={"Cache-Control": "no-store"})
    request.app.state.stats.note("l:" + ch["uuid"], _pid(request))  # play log row for this profile
    dt = devices.dt_of(request)
    return Response(
        devices.tag_playlist(body, dt) if dt else body, media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-cache"}
    )


async def live_release(request):
    """Client stopped watching (zap, close, page hide). POST for sendBeacon."""
    vid = _vid(request)
    if vid:
        request.app.state.live.release((await _channel(request))["uuid"], vid)
    return Response(status_code=204)


async def live_tracks(request):
    return JSONResponse(request.app.state.live.tracks((await _channel(request))["uuid"]),
                        headers={"Cache-Control": "no-store"})


async def live_now(request):
    """1.2.0.1 {"l": [{t, s, e}]}: the channel's airing + next programmes (epoch s) from guide data in memory, for
    the TV mini player caption off the Live page. Never fetches; [] when the guide is not loaded yet."""
    ch = await _channel(request)
    g = getattr(request.app.state, "guide", None)
    try:
        progs = await g.mem() if g is not None else None
    except Exception:
        progs = None
    return JSONResponse({"l": tvrows.now_list(progs, ch["id"], tvrows._now())}, headers={"Cache-Control": "no-store"})


async def live_info(request):
    return JSONResponse(await request.app.state.live.stats((await _channel(request))["uuid"]),
                        headers={"Cache-Control": "no-store"})


async def live_source(request):
    """{"n", "m"}: the Dispatcharr stream (n of m) the channel plays now, for the "Still trying" note; {} unknown."""
    ch = await _channel(request)
    return JSONResponse(await request.app.state.srcinfo.get(ch["id"], ch["uuid"]), headers={"Cache-Control": "no-store"})


async def live_segment(request):
    f = request.app.state.live.segment((await _channel(request))["uuid"], request.path_params["seq"])
    if f is None:
        raise HTTPException(404)
    return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "public, max-age=60"})


LOGO_CC = "public, max-age=86400, stale-while-revalidate=604800"
# VOD poster ids are Dispatcharr VOD logo rows, one per source URL (a new poster URL is a new id):
# same id, same image, so the browser keeps it for 30 days without asking again
POSTER_CC = "public, max-age=2592000, immutable"
NO_IMG = {"Cache-Control": "no-store"}  # 204 "no image": never cached (it may be a short outage)


def _img(request, hit, cc):
    """Image answer with a content ETag: a revalidation (after max-age) costs a 304, not the bytes."""
    if hit is None:
        return Response(status_code=204, headers=NO_IMG)
    etag = '"' + hashlib.blake2b(hit[0], digest_size=8).hexdigest() + '"'
    h = {"Cache-Control": cc, "ETag": etag}
    if etag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=h)
    return Response(hit[0], media_type=hit[1], headers=h)


async def logo(request):
    return _img(request, await request.app.state.logos.get(request.path_params["lid"]), LOGO_CC)


async def vod_poster(request):
    return _img(request, await request.app.state.posters.get(request.path_params["lid"]), POSTER_CC)


def _int(v, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


def _cat(request, kind=None):
    """Local index for ?kind= (movie by default)."""
    kind = kind or request.query_params.get("kind", "movie")
    return request.app.state.series if kind == "series" else request.app.state.catalog


async def vod_movies(request):
    return await _vod_list(request, "movie")


async def vod_series(request):
    return await _vod_list(request, "series")


async def _list_kw(request, kind, q, search, page):
    """Grid filter kwargs (catalog.list) from the query: shared by the grid and the dev111 smart rows, so a row
    runs exactly the grid's query (same SQL, kid cap, memo key)."""
    sort = q.get("sort", "year")
    try:
        rating = float(q.get("min_rating") or 0)
    except ValueError:
        rating = 0
    genres = tuple(sorted({g.strip()[:40] for g in q.get("genre", "").split(",") if g.strip()}))[:10]
    kw = dict(sort=sort if sort in SORTS else "year", q=search,
              year_from=_int(q.get("year_from"), 1800, 2200), year_to=_int(q.get("year_to"), 1800, 2200),
              min_rating=rating if 0 < rating <= 10 else None, genres=genres,
              all_genres=q.get("gmode") != "any", tmdb=q.get("tmdb") == "1", page=page,
              category=(q.get("category") or "").strip()[:200], coll=1 if q.get("coll") == "1" else 0)  # q4k (4K chip) gone since dev52: ignored
    ws = q.get("ws", "")
    pb = getattr(request.app.state, "playback", None)
    if ws in WATCH and pb:  # profile-scoped played marks (memo until a progress change)
        pid = _pid(request)
        marks = pb.marks_memo.get(pid) or await asyncio.to_thread(pb.watch_marks, pid)
        kw.update(ws=ws, marks=marks[kind])
    kd = getattr(request.app.state, "kids", None)
    if kd is not None and kd.cfg:
        r = kd.ranks.get(_pid(request))
        if r is not None:  # kid profile: its age cap in SQL (0 = none: refused before reaching here)
            ce = request.app.state.certs
            kw.update(cap=r[0] if kind == "movie" else r[1], capgen=ce.gen)
    return kw


async def _vod_list(request, kind):
    """Movies/Series grid: local index (sort/filter/search in SQL); straight
    from Dispatcharr (search + year order only) until the first index build ends."""
    q = request.query_params
    search = clean_q(q.get("q") or q.get("search") or "")  # same cleanup as the Dashboard search box
    try:
        page = max(1, min(100000, int(q.get("page", 1))))
    except ValueError:
        page = 1
    cat = _cat(request, kind)
    if cat.ready:
        kw = await _list_kw(request, kind, q, search, page)
        b = await cat.alist(**kw)  # memo hit on the loop, cold build on the read pool
        # warm this page's posters (12 at once) now; the next page (body + posters) after the answer
        posters = request.app.state.posters
        posters.prefetch(b.pids)
        if b.pids and b"\"more\":true" in b.raw:
            kw["page"] = page + 1
            _bg(_next_page(cat, posters, kw))
        return b.response(request)
    kd = getattr(request.app.state, "kids", None)
    if kd is not None and kd.is_kid(_pid(request)):  # index not built yet: no ratings to check, nothing for kids
        return JSONResponse({"count": 0, "page": page, "more": False, "items": [], "index": False})
    try:
        return (await request.app.state.vod.movies(search, min(page, 1000), cat.k.path)).response(request)
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)


async def vod_movies_row(request):
    return await _vod_row(request, "movie")


async def vod_series_row(request):
    return await _vod_row(request, "series")


async def _vod_row(request, kind):
    """dev111 smart home row (saved Refine filter, prefs smartRows): the grid's query (same params as
    /api/vod/movies|series, _list_kw) -> {count, items: first ROW_N cards}; memo per filter + kid cap, ETag/304.
    Before the first index build, or a kid profile without a cap for this kind: empty (the row hides)."""
    q = request.query_params
    cat = _cat(request, kind)
    empty = JSONResponse({"count": 0, "items": [], "index": cat.ready}, headers={"Cache-Control": "no-store"})
    if not cat.ready:
        return empty
    kw = await _list_kw(request, kind, q, clean_q(q.get("q") or ""), 1)
    kd = getattr(request.app.state, "kids", None)
    if kd is not None and kd.is_kid(_pid(request)) and not kw.get("cap"):
        return empty  # belt and braces: kids.refuse already stops a kind the kid cap shuts
    b = await cat.arow(**kw)
    request.app.state.posters.prefetch(b.pids)
    return b.response(request)


_tasks = set()  # strong refs of fire-and-forget tasks


def _bg(coro):
    t = asyncio.ensure_future(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def _next_page(cat, posters, kw):
    """Grid prefetch: page N+1 body (memo) and its posters, in the background (never delays page N)."""
    try:
        posters.prefetch((await cat.alist(**kw)).pids)
    except Exception as e:
        logging.getLogger("zapp").debug("next page prefetch: %s", type(e).__name__)


async def vod_genres(request):
    return (await _cat(request).agenres()).response(request)


async def vod_categories(request):
    return (await _cat(request).acategories()).response(request)


async def vod_shelf(request):
    """Catalog tab shelf page: ?id=new|added|popular|genres|g:<Genre>|svc:<Service>:new|pop|hero|allnew|allpop|because|
    later|liked|collections|similar:<movie|series>:<id> (title page More like this), &page= (from 0; allnew/allpop = View all
    pages, PAGE_ALL per page, + total), &seed= (because, 0-2). svc names: only the ones GET /api/vod/services lists."""
    q = request.query_params
    sid = (q.get("id") or "").strip()[:60]
    page = _int(q.get("page") or 0, 0, PAGES_MAX if sid.startswith("svc:") else 50)
    seed = _int(q.get("seed") or 0, 0, 2)
    if page is None or seed is None:
        return JSONResponse({"error": "bad page"}, status_code=400)
    b = await request.app.state.shelves.body(sid, page, seed, _pid(request))
    if b is None:
        return JSONResponse({"error": "unknown shelf"}, status_code=404)
    return b.response(request)


async def vod_collection(request):
    """Collection page / title page row: ?key=<slug> (also &name=<raw TMDB name>, used when the key is unknown:
    a slug clash can re-key a name). {key, name, title, n, y0, y1, art, parts: [card + tmdb + w?]}; 404 unknown."""
    q = request.query_params
    key, name = (q.get("key") or "").strip()[:120], (q.get("name") or "").strip()[:200]
    if not key and not name:
        return JSONResponse({"error": "key or name"}, status_code=400)
    b = await request.app.state.colls.body(key, name, _pid(request))
    if b is None:
        return JSONResponse({"error": "unknown collection"}, status_code=404)
    return b.response(request)


async def search(request):
    """Catalog page search box: ?q= (2+ chars) -> top channels, movies and series plus total counts."""
    k = getattr(request.app.state, "kids", None)
    pid = _pid(request)
    vod = k is None or k.vod_ok(pid)
    return (await request.app.state.search.body(request.query_params.get("q") or "", pid, vod)).response(request)


async def vod_services(request):
    """Streaming services with titles (Dispatcharr categories named per service), in Catalog box order."""
    return (await request.app.state.shelves.aservices())[2].response(request)


async def vod_later(request):
    """Watch later list (local only): lean cards, newest first."""
    return JSONResponse({"items": request.app.state.shelves.later_cards(_pid(request))},
                        headers={"Cache-Control": "no-store"})


async def vod_later_ids(request):
    """Saved title ids per kind, for the Watch later buttons (one small cached body)."""
    return request.app.state.shelves.later_ids(_pid(request)).response(request)


async def vod_later_one(request):
    """PUT adds, DELETE removes. 204; 404 for an unknown kind or title."""
    pp = request.path_params
    if not request.app.state.shelves.later_set(pp["kind"], pp["id"], request.method == "PUT", _pid(request)):
        return JSONResponse({"error": "unknown title"}, status_code=404)
    return Response(status_code=204)


async def vod_liked(request):
    """Liked titles (local only, never synced): lean cards, newest first."""
    return JSONResponse({"items": request.app.state.shelves.liked_cards(_pid(request))},
                        headers={"Cache-Control": "no-store"})


async def vod_liked_ids(request):
    """Liked title ids per kind, for the thumbs-up buttons (one small cached body)."""
    return request.app.state.shelves.liked_ids(_pid(request)).response(request)


async def vod_liked_one(request):
    """PUT likes, DELETE unlikes. 204; 404 for an unknown kind or title."""
    pp = request.path_params
    if not request.app.state.shelves.liked_set(pp["kind"], pp["id"], request.method == "PUT", _pid(request)):
        return JSONResponse({"error": "unknown title"}, status_code=404)
    return Response(status_code=204)


async def vod_fill(request):
    cat = _cat(request)
    st = cat.fill_cached() or await db.run(cat.fill)  # two COUNT scans: off the loop
    th = getattr(request.app.state, "themes", None)
    if th is not None:  # theme search data (keywords, cast, plot) fill: counts cached 30 s
        st = {**st, "themes": await db.run(th.progress, cat.k.kind)}
    return JSONResponse(st, headers={"Cache-Control": "no-cache"})


def _key(request):
    """Player key: movie id (int) or 'e<episode id>'."""
    pp = request.path_params
    return pp["mid"] if "mid" in pp else f"e{pp['eid']}"


def _moved(n):
    """404 backstop answer (backstop.py): the title lives on under id n (the player follows it), else plain 404."""
    return JSONResponse({"error": "not found", **({"moved": n} if n is not None else {})}, status_code=404,
                        headers={"Cache-Control": "no-store"})


async def _gone(request, mid):
    """A Dispatcharr 404 for info / play: the title's new id (vod_remap, episodes also by season + episode),
    else the VOD probe is armed (rate limited) and the answer is a plain 404."""
    bs = request.app.state.backstop
    if isinstance(mid, str):
        return _moved(await bs.episode(int(mid[1:])))
    return _moved(bs.find("movie", mid))


async def vod_info(request):
    mid = _key(request)
    if getattr(request.app.state.vod, "moved", None):
        request.app.state.vod.was_moved(mid, _vid(request))  # dev131: a fresh start: the moved mark is done
    try:
        info = await request.app.state.vod.info(mid, refresh=request.query_params.get("refresh") == "1",
                                                v=_vid(request))
        if isinstance(mid, str):  # episode: series + next/previous (fresh, not part of the probe cache)
            info = {**info, **await request.app.state.shows.nav(int(mid[1:]))}
    except SourceBusy as e:
        return _busy(e.account, e.rec, request)
    except UpstreamDown as e:
        info = _stale_info(request.app.state.vod, mid)
        if info is None:
            return _held(e)
    except Exception as e:
        if is404(e):
            return await _gone(request, mid)
        b = _upstream_busy(request.app.state.vod, mid, _vid(request))
        if b is not None:
            return _busy(b)  # every source refused: no free connection (not a broken title)
        info = _stale_info(request.app.state.vod, mid) if _is5xx(e) else None
        if info is None:
            _log.warning("vod info %s failed: %r", mid, e, exc_info=not _is5xx(e))
            return _down_json(_is5xx(e)) if _is5xx(e) else JSONResponse({"error": "upstream error"}, status_code=502)
    srcs = getattr(request.app.state, "sources", None)
    if srcs is not None and srcs.pick:  # a hand pick that another source stands in for: the player says so
        try:
            fb = await srcs.fell_back(mid)
        except Exception:
            fb = None
        if fb:
            info = {**info, "fellBack": fb}
    ep = isinstance(mid, str)
    res = await asyncio.to_thread(request.app.state.playback.resume_of, "episode" if ep else "movie",
                                  int(mid[1:]) if ep else mid, _pid(request))
    if res:
        info = {**info, "resume": res}
    os_ = getattr(request.app.state, "osubs", None)
    if os_ is not None:  # dev114: cached online subs + this profile's pick (one indexed read; none = no field)
        k = request.app.state.kids if hasattr(request.app.state, "kids") else None
        o = os_.info_of(mid, _pid(request), k is not None and k.is_kid(_pid(request)))
        if o is not None:
            info = {**info, "osubs": o}
    tm = await _tm_for(request.app.state.vod, info, mid)
    n = znative.answer(info, request.query_params.get("cap"), tm)
    if n is not None:  # dev118: native player plan for a valid ?cap= (none / bad cap = no field)
        info = {**info, "native": n}
    else:
        w = znative.web_hdr(info, tm)
        if w is not None:  # 1.1.2: web players (no cap) get the HDR transcode note (1.1.2.1: any HDR title, shown in transcode)
            info = {**info, "hdr_tx": w}
    return JSONResponse(info, headers={"Cache-Control": "no-cache"})


async def _tm_for(vod, info, mid) -> bool:
    """1.1.2: True when a transcode of this title is tone-mapped (HDR source, OpenCL ok). SDR titles: no wait."""
    f = getattr(vod, "tonemap", None)
    return bool(f and await f(info, mid))


def _quiet_rest(state) -> bool:
    """dev136 pre-warm gate (beside the VOD sessions Vod.quiet checks): no live job, no recording running.
    Memory only (the DVR list is the cached one)."""
    if getattr(getattr(state, "live", None), "jobs", None):
        return False
    rows = getattr(getattr(state, "dvr", None), "rows", None) or ()
    return not any(r.get("status") == "recording" for r in rows if isinstance(r, dict))


async def _left(request):
    """Returns once the client closed the request (an aborted fetch)."""
    while True:
        m = await request.receive()
        if m.get("type") == "http.disconnect":
            return


async def vod_warm(request):
    """dev136 title page pre-warm: GET runs the quick probe of a title with no cached probe while nothing else
    plays (Vod.warm: one at a time, skips silently), so Play starts fast; the answer waits for it. An aborted
    request (the page left) or DELETE cancels it (ffprobe killed, upstream dropped), unless Play joined it.
    Same kid / permission rules as /info (same path prefix)."""
    vod = request.app.state.vod
    mid = _key(request)
    if request.method == "DELETE":
        vod.unwarm("page left", mid)
        return Response(status_code=204)
    try:
        res = await vod.warm(mid)
    except Exception as e:
        _log.debug("vod warm %s: %s", mid, type(e).__name__)
        res = "failed"
    if isinstance(res, str):
        return JSONResponse({"warm": res}, headers={"Cache-Control": "no-store"})
    gone = asyncio.create_task(_left(request))
    try:
        await asyncio.wait({res, gone}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        gone.cancel()
    if not res.done():
        vod.unwarm("page left", mid)  # no-op once a play joined it
        return Response(status_code=204)
    st = "cancelled" if res.cancelled() else (res.result() if res.exception() is None else "failed")
    return JSONResponse({"warm": st}, headers={"Cache-Control": "no-store"})


# ---------- dev114: online subtitles ----------
_OS_ERR = {"off": 404, "kid": 403, "bad": 400, "big": 422, "pack": 422, "empty": 422, "key": 502, "down": 502}


def _os_err(code):
    return JSONResponse({"error": code}, status_code=_OS_ERR.get(code, 400), headers={"Cache-Control": "no-store"})


def _os_ctx(request, search=False):
    """(service, error response or None). search=True: kid profiles refused (cached subs only for kids)."""
    os_ = getattr(request.app.state, "osubs", None)
    if os_ is None:
        return None, _os_err("off")
    if search:
        k = getattr(request.app.state, "kids", None)
        if k is not None and k.is_kid(_pid(request)):
            return os_, _os_err("kid")
        if not os_.on:
            return os_, _os_err("off")
    return os_, None


async def osubs_key(request):
    """GET /api/settings/osubs -> {"set": bool, "provider"} (never the key). PUT {"key": str} (admin; "" clears)."""
    os_ = getattr(request.app.state, "osubs", None)
    h = {"Cache-Control": "no-store"}
    if os_ is None:
        return JSONResponse({"set": False, "provider": ""}, headers=h)
    if request.method == "PUT":
        raw = await _capped_body(request, 1024)
        try:
            v = json.loads(raw) if raw is not None else None
        except ValueError:
            v = None
        key = v.get("key") if isinstance(v, dict) else None
        key = key.strip() if isinstance(key, str) else None
        if key is None or (key and not zosubs.ok_key(key)):
            return JSONResponse({"error": "bad key"}, status_code=400, headers=h)
        os_.set_key(key)
        _log.info("online subtitles key %s", "set" if key else "cleared")
    return JSONResponse(os_.status(), headers=h)


async def osubs_search(request):
    """GET /api/vod/{movies|episodes}/<id>/osubs/search?lang=en,de -> {"items": [{ref, name, lang, hi, dl}],
    "q": {kind, name, year, season, episode}}. Not for kid profiles."""
    os_, err = _os_ctx(request, True)
    if err:
        return err
    mid = _key(request)
    langs = zosubs.clean_langs(request.query_params.get("lang", ""))
    try:
        q = await zosubs.query_of(request.app.state, mid)
        items = await os_.search(mid, q, langs)
    except zosubs.SubError as e:
        return _os_err(e.code)
    except Exception as e:
        _log.warning("subtitle search %s: %s", mid, type(e).__name__)
        return _os_err("down")
    shown = {k: q.get(k) for k in ("kind", "name", "year", "season", "episode")}
    return JSONResponse({"items": items, "q": shown}, headers={"Cache-Control": "no-store"})


async def osubs_get(request):
    """POST .../osubs/get {"ref"}: download + convert + cache one result of this title's search -> {"sub": {id,
    lang, name, hi}}; it becomes this profile's pick. Not for kid profiles."""
    os_, err = _os_ctx(request, True)
    if err:
        return err
    mid = _key(request)
    raw = await _capped_body(request, 1024)
    try:
        ref = (json.loads(raw) or {}).get("ref") if raw is not None else None
    except (ValueError, AttributeError):
        ref = None
    if not isinstance(ref, str):
        return _os_err("bad")
    try:
        q = await zosubs.query_of(request.app.state, mid)
        sub = await os_.get(mid, ref, q)
        os_.set_pick(mid, _pid(request), sub["id"])
    except zosubs.SubError as e:
        return _os_err(e.code)
    except Exception as e:
        _log.warning("subtitle download %s: %s", mid, type(e).__name__)
        return _os_err("down")
    return JSONResponse({"sub": sub}, headers={"Cache-Control": "no-store"})


async def osubs_pick(request):
    """PUT .../osubs/pick {"id": sub id | null}: this profile's remembered online sub for the title (kids too)."""
    os_, err = _os_ctx(request)
    if err:
        return err
    raw = await _capped_body(request, 256)
    try:
        v = json.loads(raw) if raw is not None else None
    except ValueError:
        v = None
    if not isinstance(v, dict) or "id" not in v:
        return _os_err("bad")
    try:
        os_.set_pick(_key(request), _pid(request), v["id"])
    except zosubs.SubError as e:
        return _os_err(e.code)
    return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})


async def osubs_file(request):
    """GET .../osubs/<sid>.vtt: one cached WebVTT of this title (kids too: kidvod title gate in front)."""
    os_, err = _os_ctx(request)
    if err:
        return err
    sid = request.path_params["sid"]
    f = os_.path_of(_key(request), sid)
    if f is None:
        return JSONResponse({"error": "not found"}, status_code=404, headers={"Cache-Control": "no-store"})
    try:
        body = await asyncio.to_thread(f.read_bytes)
    except OSError:
        return JSONResponse({"error": "not found"}, status_code=404, headers={"Cache-Control": "no-store"})
    h = {"ETag": f'"{sid}"', "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"}
    if request.headers.get("if-none-match") == h["ETag"]:
        return Response(status_code=304, headers=h)
    return Response(body, media_type="text/vtt; charset=utf-8", headers=h)


def marks_body(info, db=None) -> bytes:
    """dev112 skip marks body of a cached probe: {"marks": [{type, start, end}]} ([] when none / old probe).
    1.1.3: db = SkipDb.marks() answer of an episode: chapters win per type, IntroDB fills the rest (each mark has
    src chapter | introdb), plus "none" (types IntroDB says are absent) and "pending" (ids still loading)."""
    m = (info or {}).get("marks")
    m = m if isinstance(m, list) else []
    if db is None:
        return json.dumps({"marks": m}, separators=(",", ":")).encode()
    out = {"marks": skipdb.merge(m, db["marks"]), "none": db["none"], "pending": db["pending"]}
    return json.dumps(out, separators=(",", ":")).encode()


def _ep_marks(state, eid, info):
    """1.1.3: IntroDB marks of an episode from memory + local reads only (never waits on the network: an unknown
    TMDB -> IMDb id is fetched in the background and the answer says pending). None: not an episode / no data."""
    sk = getattr(state, "skipdb", None)
    shows = getattr(state, "shows", None)
    if sk is None or shows is None:
        return None
    e = shows.eps.get(eid)
    if not e or not e.get("sid"):
        return None
    hit = shows.infos.get(e["sid"])
    tid = hit and hit[1].get("tmdb_id")
    if not tid:
        row = state.db.execute("SELECT tmdb_id FROM series WHERE id=?", (e["sid"],)).fetchone()
        tid = row and row[0]
    try:
        tid = int(tid) if tid else None
    except (TypeError, ValueError):
        tid = None
    dur = (info or {}).get("duration") or e.get("dur") or 0
    try:
        dur = float(dur)
    except (TypeError, ValueError):
        dur = 0.0
    return sk.marks(tid, e.get("s"), e.get("n"), dur)


async def vod_marks(request):
    """dev112: GET /api/vod/{movies|episodes}/<id>/marks -> skip marks from the cached probe only (never a
    probe, never a source open: no marks before the first play). ETag + 304. Kids: same title gate as playback
    (kidvod path ids). 1.1.3: episodes also get IntroDB marks (skipdb.py, local data; never blocks)."""
    mid = _key(request)
    st = request.app.state
    info = await asyncio.to_thread(st.vod._cached_info, mid)
    db_m = None
    if isinstance(mid, str):
        try:
            db_m = _ep_marks(st, int(mid[1:]), info)
        except Exception as e:  # never fails the marks: chapters only
            logging.getLogger("zapp").warning("episode marks: %s", type(e).__name__)
    body = marks_body(info, db_m)
    if db_m and db_m["pending"]:
        return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})
    tag = '"m' + hashlib.blake2s(body, digest_size=8).hexdigest() + '"'
    h = {"ETag": tag, "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=h)
    return Response(body, media_type="application/json", headers=h)


def _rec_title(request, rb) -> str:
    """Title of the recording that holds a slot, for a "slot busy" answer: blank for a kid profile unless that
    recording is marked kid OK (cached list, no call)."""
    t = rb.get("title") or ""
    k = getattr(request.app.state, "kids", None)
    if not t or k is None or not k.is_kid(_pid(request)):
        return t
    rows = getattr(getattr(request.app.state, "dvr", None), "rows", None) or ()
    r = next((r for r in rows if isinstance(r, dict) and r.get("id") == rb.get("rec")), None)
    return t if r is not None and r.get("kid_ok") is True else ""


def _busy(account, rec=None, request=None):
    """503 for a picked source with no free slot: the player says "Source busy" with a retry (no fallback).
    dev106: rec = {rec, title} when the slot is held for a recording about to start (same retry loop)."""
    d = {"error": "source busy", "reason": "busy", "account": account}
    if rec:
        d |= {"rec": rec.get("rec"), "title": _rec_title(request, rec) if request is not None else ""}
    return JSONResponse(d, status_code=503, headers={"Cache-Control": "no-store"})


def _upstream_busy(vod, mid, v=""):
    src = vod.sources.get(vod._sk(mid, v))
    return src.account if src is not None and src.status in BUSY else None


def _vid(request) -> str:
    """Player viewer id (?v=): its own session per player, so two players of one title never clash."""
    return ok_viewer(request.query_params.get("v"))


PROVIDER_DOWN = "Provider is down, try another source or later"


def _is5xx(e) -> int:
    """HTTP status (500+) of an upstream error, else 0."""
    st = getattr(getattr(e, "response", None), "status_code", None)
    return st if isinstance(st, int) and st >= 500 else 0


async def _alts(request, mid) -> dict | None:
    """dev149: VOD title with an explicit source pick that failed: {"code": "try_another", "sources": [...]} lists
    the other working sources so the player can ASK the user (never a silent switch). None = no pick / no other."""
    try:
        src = request.app.state.sources
        if not await src._pick(mid):
            return None
        st = await asyncio.wait_for(src.state(mid), 1.5)
    except Exception:
        return None
    cur = st.get("pick")
    out = [{"account": s["account"], "name": s["name"], "quality": s["quality"]}
           for s in st.get("sources", []) if s["account"] != cur and not s["failed"]]
    return {"code": "try_another", "sources": out} if out else None


def _down_json(st: int, hint=None):
    zhealth.COUNTERS.inc("provider_down")
    """Structured provider-down answer (no stack trace). 502 + reason upstream: the player already retries on it."""
    return JSONResponse({"error": "provider error", "reason": "upstream", "status": st, "retry": 5, "tries": 1,
                         "code": "provider_down", "message": PROVIDER_DOWN, **({"hint": hint} if hint else {})}, status_code=502,
                        headers={"Cache-Control": "no-store", "Retry-After": "5"})


def _stale_info(vod, mid):
    """Last-good probe of this title (kept in the cache table), served while the provider is down."""
    try:
        h = vod._cached_info(mid)
    except Exception:
        return None
    return {**h, "stale": True} if h and "tracks" in h else None


def _held(e, hint=None):
    zhealth.COUNTERS.inc("provider_down")
    """502 while the title's source is held after an upstream 5xx: nothing opened upstream; the player waits
    Retry-After (2, 5, 15, 30 s), then the same or the next source."""
    w = max(1, int(-(-e.wait // 1)))  # whole seconds, rounded up
    return JSONResponse({"error": "provider error", "reason": "upstream", "status": e.status, "retry": w,
                         "tries": e.fails, "code": "provider_down", "message": PROVIDER_DOWN,
                         **({"stuck": True, "message": "Provider slot stuck, retry in a minute"}
                            if isinstance(e, SlotStuck) else {}),
                         **({"hint": hint} if hint else {})}, status_code=502,
                        headers={"Cache-Control": "no-store", "Retry-After": str(w)})


def _src_moved():
    """dev131: 409 = this title moved to a faster source under the player: it re-sources at the same spot."""
    return JSONResponse({"error": "source moved", "reason": "moved"}, status_code=409,
                        headers={"Cache-Control": "no-store"})


def _overloaded(e):
    """429: too many ffmpeg jobs (remux/transcode) at once; the player says so (no source switch)."""
    _log.info("vod: %s", e)
    return JSONResponse({"error": "server busy", "reason": "load"}, status_code=429,
                        headers={"Cache-Control": "no-store", "Retry-After": "10"})


async def vod_played(request):
    """Played marks for cards and episode lists (Zapp positions + AerioTV progress), cached until a change."""
    pb = request.app.state.playback
    pid = _pid(request)
    body = pb.played_body.get(pid) or await asyncio.to_thread(pb.played, pid)
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})


RESUME_MAX = 512  # bytes


async def vod_resume(request):
    """Player position report: {"kind": "movie"|"episode", "id", "sid"?, "pos", "dur", "ev"?} (s). 204.
    Tiny, off the stream path; the player sends one every ~15 s while playing and on pause/close.
    dev116: ev = play | pause | stop feeds the Trakt scrobble of a linked profile (queued, never awaited here)."""
    raw = await _capped_body(request, RESUME_MAX)
    if raw is None:
        return JSONResponse({"error": "too large"}, status_code=413)
    try:
        d = json.loads(raw)
    except ValueError:
        d = None
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x == x  # noqa: E731
    pid = lambda x: isinstance(x, int) and not isinstance(x, bool) and 0 < x < 2 ** 53  # noqa: E731
    if not (isinstance(d, dict) and d.get("kind") in ("movie", "episode") and pid(d.get("id"))
            and num(d.get("pos")) and num(d.get("dur")) and 0 < d["dur"] <= 2 * 86400
            and 0 <= d["pos"] <= d["dur"] * 1.05 and (d.get("sid") is None or pid(d.get("sid")))
            and d.get("ev") in (None, "play", "pause", "stop")):
        return JSONResponse({"error": "bad report"}, status_code=400)
    sid = d.get("sid") if d["kind"] == "episode" else None
    p = _pid(request)
    await asyncio.to_thread(request.app.state.playback.report, d["kind"], d["id"], sid,
                            float(min(d["pos"], d["dur"])), float(d["dur"]), p)
    tr = getattr(request.app.state, "trakt", None)
    if tr is not None and d.get("ev") and tr.linked(p):  # dev116: queue only (the send runs in its own task)
        tr.progress(p, d["kind"], d["id"], float(min(d["pos"], d["dur"])), float(d["dur"]), d["ev"])
    return Response(status_code=204)


async def vod_continue(request):
    """Continue watching cards of the active profile (Movies / Series pages): [{kind, id, sid?, name, sub?,
    pos, dur, poster, backdrop, ...}], newest first. ?kind=movie|episode keeps one kind."""
    rows = await request.app.state.playback.resume_list(_pid(request))
    k = request.query_params.get("kind")
    if k in ("movie", "episode"):
        rows = [r for r in rows if r.get("kind") == k]
    h = {"Cache-Control": "no-store"}
    if request.app.state.playback.eps_loading():  # next-up episode lists still loading: the page asks again
        h["X-Zapp-Pending"] = "1"
    return JSONResponse(rows, headers=h)


MARK_MAX = 64 * 1024  # bytes: a whole long series in one mark
_posint = lambda x: isinstance(x, int) and not isinstance(x, bool) and 0 < x < 2 ** 53  # noqa: E731


async def _small_json(request, limit):
    raw = await _capped_body(request, limit)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _key_ok(given, want) -> bool:
    """dev105: constant-time secret key compare (ffmpeg's local links)."""
    return isinstance(given, str) and isinstance(want, str) and bool(want) and hmac.compare_digest(
        given.encode(), want.encode())


async def vod_continue_hide(request):
    """POST {"kind": "movie"|"series"|"episode", "id"}: leave it out of Continue watching (resume spot kept) until
    it is played again. 204."""
    d = await _small_json(request, 256)
    if not (isinstance(d, dict) and d.get("kind") in ("movie", "series", "episode") and _posint(d.get("id"))):
        return JSONResponse({"error": "bad request"}, status_code=400)
    await asyncio.to_thread(request.app.state.playback.hide, d["kind"], d["id"], _pid(request))
    return Response(status_code=204)


async def vod_watched(request):
    """POST {"watched": bool, "items": [{"kind": "movie"|"episode", "id", "sid"?}]} (max 5000): mark watched
    (resume spot at the end) or unwatched (back to 0). 204."""
    d = await _small_json(request, MARK_MAX)
    items = d.get("items") if isinstance(d, dict) else None
    if not (isinstance(items, list) and 0 < len(items) <= 5000 and isinstance(d.get("watched"), bool)):
        return JSONResponse({"error": "bad request"}, status_code=400)
    out = []
    for x in items:
        if not (isinstance(x, dict) and x.get("kind") in ("movie", "episode") and _posint(x.get("id"))
                and (x.get("sid") is None or _posint(x.get("sid")))):
            return JSONResponse({"error": "bad item"}, status_code=400)
        out.append((x["kind"], x["id"], x.get("sid") if x["kind"] == "episode" else None))
    await asyncio.to_thread(request.app.state.playback.mark, out, d["watched"], _pid(request))
    return Response(status_code=204)


async def history_page(request):
    """Watch history of the active profile (My Zapp > History): ?page=N (0-based, 50 rows each)."""
    try:
        n = int(request.query_params.get("page") or 0)
    except ValueError:
        n = 0
    d = await asyncio.to_thread(request.app.state.history.page, _pid(request), max(0, min(n, 100000)))
    return JSONResponse(d, headers={"Cache-Control": "no-store"})


async def history_remove(request):
    """POST {"items": [{"kind": "movie"|"episode", "id"}]} (max 500): out of the history (Zapp only) until
    played again. 204."""
    d = await _small_json(request, 32 * 1024)
    items = d.get("items") if isinstance(d, dict) else None
    if not (isinstance(items, list) and 0 < len(items) <= REMOVE_MAX):
        return JSONResponse({"error": "bad request"}, status_code=400)
    out = []
    for x in items:
        if not (isinstance(x, dict) and x.get("kind") in ("movie", "episode") and _posint(x.get("id"))):
            return JSONResponse({"error": "bad item"}, status_code=400)
        out.append((x["kind"], x["id"]))
    await asyncio.to_thread(request.app.state.history.remove, out, _pid(request))
    return Response(status_code=204)


async def history_clear(request):
    """POST {"all": true}: hide the whole history of the active profile (Zapp only). {"n": hidden}."""
    d = await _small_json(request, 64)
    if not (isinstance(d, dict) and d.get("all") is True):
        return JSONResponse({"error": "bad request"}, status_code=400)
    n = await asyncio.to_thread(request.app.state.history.clear, _pid(request))
    return JSONResponse({"n": n}, headers={"Cache-Control": "no-store"})


# Title/person pages: a short browser cache keeps back/forward instant
PAGE_CC = "private, max-age=300"


def _down(cat, cid):
    """502 when Dispatcharr fails: the index card (name, year, poster) rides along so the page still
    shows the title and Play."""
    return JSONResponse({"error": "dispatcharr unavailable", "basic": cat.card(cid), "code": "provider_down",
                         "message": PROVIDER_DOWN}, status_code=502)


async def _details(request, kind, i, get, cat):
    """Title page body. A Dispatcharr 404 asks the backstop: a new id (vod_remap) serves that title's body (its
    "id" differs: the page follows it, no second request); none: VOD probe armed (rate limited), 404."""
    try:
        b = await get(i)
        if b is None:
            n = request.app.state.backstop.find(kind, i)
            b = await get(n) if n is not None else None
    except Exception:
        return _down(cat, i)
    if b is None:
        return JSONResponse({"error": "not found"}, status_code=404, headers={"Cache-Control": "no-store"})
    return b.response(request, "no-store" if b.pending else PAGE_CC)  # dev135: a filling body is asked again


async def vod_details(request):
    st = request.app.state
    return await _details(request, "movie", request.path_params["mid"], st.tmdb.details, st.catalog)


async def series_details(request):
    st = request.app.state
    return await _details(request, "series", request.path_params["sid"], st.shows.details, st.series)


async def series_refresh(request):
    """POST: "Refresh episodes" (Dispatcharr asks the provider now). 200 = the new details body."""
    try:
        st, b, wait = await request.app.state.shows.refresh(request.path_params["sid"])
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    if st == 429:
        return JSONResponse({"error": "busy", "wait": wait}, status_code=429, headers={"Retry-After": str(wait)})
    if b is None:
        raise HTTPException(404)
    return b.response(request, "no-store")


async def series_season(request):
    try:
        b = await request.app.state.shows.season(request.path_params["sid"], request.path_params["n"])
    except Exception:
        return JSONResponse({"error": "unavailable"}, status_code=502)
    return b.response(request, PAGE_CC)


async def vod_still(request):
    """Episode image from Dispatcharr (when TMDB has no still)."""
    return _img(request, await request.app.state.stills.get(request.path_params["eid"]), LOGO_CC)


async def vod_trailer(request):
    """dev83: trailer id from TMDB /videos for a title the index knows (?kind=movie|series&tmdb=<id>), for title
    pages whose details carry none. Kid profiles are refused before this (kids DENY)."""
    q = request.query_params
    kind, tid = q.get("kind"), q.get("tmdb", "")
    if kind not in ("movie", "series") or not tid.isdigit() or not 0 < int(tid) < 2 ** 31:
        return JSONResponse({"error": "bad request"}, status_code=400)
    st = request.app.state
    tid = int(tid)
    try:
        known = st.db.execute(f"SELECT 1 FROM {'movies' if kind == 'movie' else 'series'} WHERE tmdb_id = ? LIMIT 1",
                              (tid,)).fetchone()
    except Exception:
        known = None
    if not known:  # only titles in the library: no open TMDB proxy
        return JSONResponse({"trailer": None}, headers={"Cache-Control": "private, max-age=3600"})
    tr = await trailer_mod.find(st.tmdb, kind, tid)
    return JSONResponse({"trailer": tr}, headers={"Cache-Control": f"private, max-age={86400 if tr else 3600}"})


async def vod_person(request):
    b = await request.app.state.tmdb.person(request.path_params["tid"])
    if b is None:
        raise HTTPException(404)
    return b.response(request, "no-cache")


async def vod_image(request):
    hit = await request.app.state.tmdb.image(request.path_params["kind"], request.path_params["name"])
    if hit is None:
        return Response(status_code=404, headers={"Cache-Control": "public, max-age=3600"})
    return Response(hit[0], media_type=hit[1], headers={"Cache-Control": IMG_CC})


async def _byte_proxy(request, mid, viewer):
    st, h, body = await request.app.state.vod.proxy(mid, request.headers.get("range"), viewer, _vid(request))
    if body is None:
        return Response(status_code=st, headers={"Cache-Control": "no-store"})
    return StreamingResponse(body, status_code=st, headers=h)


async def vod_play(request):
    vod = request.app.state.vod
    mid = _key(request)
    mode = request.query_params.get("mode", "auto")
    if mode not in MODES and mode != "auto":
        raise HTTPException(400)
    try:
        a = _aidx(request, MAX_AUDIO) or 0
    except ValueError:
        raise HTTPException(400)
    if getattr(vod, "moved", None) and vod.was_moved(mid, _vid(request)):
        return _src_moved()
    try:
        info = await vod.info(mid, v=_vid(request))
    except SourceBusy as e:
        return _busy(e.account, e.rec, request)
    except UpstreamDown as e:
        return _held(e, await _alts(request, mid))
    except Exception as e:
        if is404(e):
            return await _gone(request, mid)
        b = _upstream_busy(vod, mid, _vid(request))
        if b is not None:
            return _busy(b)
        if _is5xx(e):
            _log.warning("vod info %s failed: %r", mid, e)
            return _down_json(_is5xx(e), await _alts(request, mid))
        _log.warning("vod info %s failed", mid, exc_info=True)
        return JSONResponse({"error": "upstream error"}, status_code=502)
    # dev118: native plan for a valid ?cap= (none / bad cap = None: every answer below byte for byte as before)
    n = znative.answer(info, request.query_params.get("cap"), await _tm_for(vod, info, mid))
    if mode == "auto":
        # dev119: the TV app's native player sends cap: auto = its plan (direct / remux / transcode) when ok
        mode = n["mode"] if n is not None and n.get("ok") and n.get("mode") in MODES else info["auto"]
    if a >= len((info.get("tracks") or {}).get("audio") or ()):
        a = 0
    if mode == "direct" and a:
        mode = "remux"  # direct play cannot pick an audio track
    ac = "aac"  # dev126: a native player's HLS audio: copy / E-AC-3 when its device takes it (web: AAC)
    if n is not None and n.get("ok") and mode != "direct":
        ac = n["ac"] if not a else znative.hls_audio(info["tracks"]["audio"][a],
                                                     znative.parse_cap(request.query_params.get("cap")))
    request.app.state.stats.note(f"v:{mid}", _pid(request))  # play log row for this profile
    if mode == "direct":
        r = await _byte_proxy(request, mid, True)
        if n is not None:
            r.headers["X-Zapp-Native"] = znative.header(n)
        return r
    v = _vid(request)
    vod.touch(mid, v)
    try:
        await vod.hls_start(mid, mode, info, warm_seg(request.query_params.get("t")), a, v, ac)
    except Overloaded as e:
        return _overloaded(e)
    except UpstreamDown as e:
        return _held(e, await _alts(request, mid))
    except Exception:
        b = _upstream_busy(vod, mid, v)
        if b is not None:
            return _busy(b)
        _log.warning("vod hls start %s %s failed", mid, mode, exc_info=True)
        return JSONResponse({"error": "stream start failed"}, status_code=502)
    dt = devices.dt_of(request)
    pl = vod.playlist(info, mode, a, v, ac)
    h = {"Cache-Control": "no-cache", "X-Zapp-Mode": mode}
    if n is not None:
        h["X-Zapp-Native"] = znative.header(n)
    return Response(devices.tag_playlist(pl, dt) if dt else pl, media_type="application/vnd.apple.mpegurl",
                    headers=h)


def warm_seg(t) -> int:
    """Warm start segment for /play?t=<s> (the resume spot): one before it, so the player's first segment (it may
    round down) falls inside the job and no second upstream open follows. No or bad t: 0."""
    try:
        s = float(t)
    except (TypeError, ValueError):
        return 0
    return max(0, int(s // SEG) - 1) if s == s and 0 < s < 864000 else 0


async def vod_segment(request):
    mode = request.path_params["mode"]
    if mode not in ("remux", "transcode"):
        raise HTTPException(404)
    try:
        a = _aidx(request, MAX_AUDIO) or 0
    except ValueError:
        raise HTTPException(400)
    ac = request.query_params.get("ac", "aac")
    if ac not in znative.HLS_AC:
        raise HTTPException(400)
    v = _vid(request)
    try:
        f = await request.app.state.vod.segment(_key(request), mode, request.path_params["seq"], a, v, ac)
    except SourceMoved:
        return _src_moved()
    except Overloaded as e:
        return _overloaded(e)
    except UpstreamDown as e:
        return _held(e)
    except Exception:
        f = None
    if f is None:
        b = _upstream_busy(request.app.state.vod, _key(request), v)
        if b is not None:
            return _busy(b)  # hls.js: 503 = no free slot (player: Source busy / next source)
        raise HTTPException(404)
    try:
        data = await asyncio.to_thread(f.read_bytes)  # ffmpeg may delete it right after
    except OSError:
        raise HTTPException(404)
    return Response(data, media_type="video/mp2t", headers={"Cache-Control": "no-cache"})


async def vod_subs(request):
    """New WebVTT cue blocks of text subtitle n of the running job (?o= byte offset, ?j= job id)."""
    o = request.query_params.get("o", "0")
    o = int(o) if o.isdigit() else 0
    r = await request.app.state.vod.subs(_key(request), request.path_params["n"], o, request.query_params.get("j", ""),
                                         _vid(request))
    return JSONResponse(r, headers={"Cache-Control": "no-store"})


async def vod_src(request):
    """Local link for ffmpeg/ffprobe (secret key): same single upstream."""
    key = request.path_params["key"]
    if dvrplay.is_rec(key):
        return await _rec_src(request, key)
    if not _key_ok(request.query_params.get("k"), request.app.state.vod.key):
        raise HTTPException(403)
    if key.isdigit():
        key = int(key)
    elif not (key[:1] == "e" and key[1:].isdigit()):
        raise HTTPException(404)
    return await _byte_proxy(request, key, False)


async def _rec_src(request, key):
    """dev99: ffmpeg/ffprobe's local link to a recording file (RecVod's own key)."""
    rv = getattr(request.app.state, "recvod", None)
    if rv is None or not _key_ok(request.query_params.get("k"), rv.key):
        raise HTTPException(403)
    st, h, body = await rv.proxy(key, request.headers.get("range"), False, _vid(request))
    if body is None:
        return Response(status_code=st, headers={"Cache-Control": "no-store"})
    return StreamingResponse(body, status_code=st, headers=h)


def _downloads(request):
    vc = getattr(request.app.state.vod, "vcache", None)
    return vc.downloads if vc is not None else None


async def vod_downloads(request):
    """GET: the download-for-later list ({enabled: false} without the cache). Kid profiles: cut to what they may
    see (kidvod, by each item's kind + id)."""
    d = _downloads(request)
    body = {"enabled": d is not None, "items": d.items(_pid(request)) if d is not None else []}
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


async def vod_download(request):
    """POST / DELETE /api/vod/{movies|episodes}/<id>/download (a kid: only allowed titles, removes only its own).
    GET: what of the playing file is on disk, as [from, to] fractions (the seek bar)."""
    d = _downloads(request)
    if request.method == "GET":
        ranges = []
        if d is not None:
            mid = _key(request)
            hit = request.app.state.vod.meta.get(mid)
            e = request.app.state.vod.vcache.entry(hit[1], mid) if hit else None
            if e is not None:
                ranges = [[round(a / e.total, 4), round(b / e.total, 4)] for a, b in e.iv]
        return JSONResponse({"enabled": d is not None, "ranges": ranges}, headers={"Cache-Control": "no-store"})
    if d is None:
        return JSONResponse({"error": "downloads are off"}, status_code=404)
    mid = _key(request)
    pid = _pid(request)
    if request.method == "DELETE":
        job = d.jobs.get(str(mid))
        kd = getattr(request.app.state, "kids", None)
        if job and kd is not None and kd.is_kid(pid) and job.get("pid") != pid:
            return JSONResponse({"error": "not yours", "message": "Another profile saved this"}, status_code=403)
        await d.remove(mid)
        return Response(status_code=204)
    m, _ = await request.app.state.vod._meta(mid)
    kind, i, sid = "movie", mid, None
    if isinstance(mid, str):
        kind, i = "episode", int(mid[1:])
        e = await request.app.state.shows.episode(i)
        sid = e.get("sid") if e else None
    try:
        job = d.add(mid, kind, i, m.get("name") or str(mid), sid, pid)
    except vodjobs.NoRoom:
        return JSONResponse({"error": "disk_low", "message": "Not enough room on the disk"}, status_code=409)
    return JSONResponse({"state": job["state"]})


async def vod_cache(request):
    """Server tab: GET used / free, DELETE clear (admin only, auth.admin_only; kids: kids.DENY)."""
    vc = getattr(request.app.state.vod, "vcache", None)
    if vc is None:
        return JSONResponse({"enabled": False}, headers={"Cache-Control": "no-store"})
    if request.method == "DELETE":
        await vc.downloads.clear()
    return JSONResponse({"enabled": True, **vc.store.stats()}, headers={"Cache-Control": "no-store"})


async def vod_release(request):
    await request.app.state.vod.release(_key(request), _vid(request))
    return Response(status_code=204)


# PWA manifest: not in every mimetypes table
mimetypes.add_type("application/manifest+json", ".webmanifest")


def _static(request, target, cc):
    # Build step leaves target.gz next to big text files: send that as-is
    gz = target.with_name(target.name + ".gz")
    if "gzip" in request.headers.get("accept-encoding", "") and gz.is_file():
        mt = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return FileResponse(
            gz, media_type=mt,
            headers={"Cache-Control": cc, "Content-Encoding": "gzip", "Vary": "Accept-Encoding"},
        )
    return FileResponse(target, headers={"Cache-Control": cc})


async def spa(request):
    path = request.path_params.get("path", "")
    if path.startswith("api/"):
        raise HTTPException(404)
    root = cfg.dist_dir.resolve()
    target = (root / path).resolve()
    if path and target.is_file() and target.is_relative_to(root):
        # Vite puts content-hashed files in assets/: safe to cache forever
        cc = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        return _static(request, target, cc)
    if path.startswith("assets/") or path in ("sw.js", "manifest.webmanifest", "favicon.svg"):
        # a file the build no longer has (an old tab's chunk after a deploy): 404, never index.html (the
        # page would then try to run HTML as a module and the service worker would cache it as that file)
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    index = root / "index.html"
    if index.is_file():
        return _static(request, index, "no-cache")
    return JSONResponse({"error": "frontend not built"}, status_code=503)


def _quality_setup(st):
    """Probe badges (quality.py): the in-memory flags, the old cached probes' 4K / 5.1 (no probe), and a quiet
    refresh when a play changes a title's flags: that kind's list / shelf / search bodies (generation, no index
    sync) and the title page body. A probe runs once per new title or source, so this is rare."""
    q = st.quality = Quality(st.db)
    try:
        n = q.backfill()
        if n:
            _log.info("quality badges: %d titles from cached probes", n)
    except Exception as e:
        _log.warning("quality backfill: %s", type(e).__name__)
    st.vod.quality = q
    st.catalog.qual = st.series.qual = st.tmdb.qual = q

    def changed(kind, i):
        cat = st.catalog if kind == "movie" else st.series if kind == "series" else None
        if cat is None:
            return
        cat.gen += 1  # list / shelf / search / similar stamps; no on_bump (no theme sync for a badge)
        cat.bodies.clear()
        (st.tmdb.bodies if kind == "movie" else st.shows.bodies).pop(f"{'d' if kind == 'movie' else 's'}{i}", None)
        sh = getattr(st, "shelves", None)
        if sh is not None:
            sh._bumped()  # warm the slow rows again (debounced)

    q.on_change.append(changed)


def _remap_setup(st):
    """dev75 VOD id remap (remap.py, inside each index build): the daily rebuild goes through dwatch (only while
    Zapp is in use); after a build moved user rows to new ids, the in-memory copies of those rows are dropped."""
    def aerio():  # AerioTV progress copy follows (dev76; App Data never written), off the loop
        try:
            asyncio.get_running_loop().run_in_executor(None, st.playback.remap_aerio)
        except RuntimeError:
            st.playback.remap_aerio()

    def forget(kind, ids):  # dev77: cached answers of the old ids go (an old link then follows via the backstop)
        try:
            if kind == "movie":
                st.tmdb.drop_moved(ids)
                st.vod.drop_moved(ids)
            elif kind == "series":
                st.shows.drop_moved(ids)
            else:
                st.vod.drop_moved([f"e{i}" for i in ids])
        except Exception as e:
            logging.getLogger("zapp").warning("remap cache drop %s: %s", kind, type(e).__name__)

    def moved(kind, stat):
        st.quality.load()
        aerio()
        st.playback._changed()
        st.shelves.changed()
        if kind == "series":
            st.shows.bodies.clear()
        forget(kind, stat.get("ids") or ())
        st.dwatch.vod_built(moved=True)

    def relinked(mapping=None):
        aerio()
        st.playback._changed()
        if mapping:
            forget("episode", list(mapping))
        st.dwatch.vod_built(moved=True)

    st.shows.on_relink = relinked
    for cat in (st.catalog, st.series):
        cat.daily = st.dwatch.daily
        cat.on_remap.append(moved)
        cat.on_built.append(st.dwatch.vod_built)


async def _logo_boot(channels):
    """dev134: load the channel list once after startup (cached copy, no wait for a client) so its logos warm."""
    try:
        await asyncio.sleep(5)
        await channels.get()
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logging.getLogger("zapp").debug("logo boot: %s", type(e).__name__)


@contextlib.asynccontextmanager
async def lifespan(app):
    app.state.db = db.connect(cfg.data_dir)
    app.state.dc = Dispatcharr(cfg.dispatcharr_url, cfg.dispatcharr_user, cfg.dispatcharr_pass)
    app.state.channels = Channels(app.state.dc, app.state.db)
    app.state.hidden = Hidden(app.state.db)
    app.state.chancolls = ChanColls(app.state.db)
    app.state.channels.on_remap = lambda: (app.state.hidden.reload(), app.state.chancolls.reload())
    app.state.guide = Guide(app.state.dc, app.state.channels, app.state.db)
    app.state.live = Live(app.state.dc, cfg.live_tmp)
    zhealth.COUNTERS.attach(cfg.data_dir)  # dev149 persistent reliability counters
    app.state.srcinfo = srcinfo.SrcInfo(app.state.dc)
    app.state.reports = reports.Reports(app.state.db)  # dev139 problem reports (prunes > 90 days)
    app.state.sports = sports.Sports(app.state.channels, app.state.hidden)  # dev140 Live now + scores (memory only)
    app.state.live.src_of = lambda u: reports.src_of(app.state, u)  # failed job: which stream (memory only)
    app.state.dvr = dvr.Dvr(app.state.dc, cfg.data_dir)
    app.state.logos = Logos(app.state.dc, cfg.data_dir)
    app.state.channels.on_logos = app.state.logos.warm  # dev134: channel logos fetched before anyone asks
    app.state.posters = Logos(app.state.dc, cfg.data_dir, "posters", "/api/vod/vodlogos/{}/cache/", (240, 360), 80,
                             upstream=12)
    vod_tmp = Path(os.environ.get("VOD_TMP") or cfg.live_tmp.parent / "vod")
    app.state.vod = Vod(app.state.dc, app.state.db, vod_tmp, cfg.port)
    store = vodcache.from_env(cfg.data_dir)  # VOD_CACHE=1: read-ahead to <data>/vod-cache (off by default)
    app.state.vod.vcache = VodCache(store) if store else None
    downloads = None
    if store:
        downloads = app.state.vod.vcache.downloads = vodjobs.Downloads(app.state.vod.vcache, app.state.vod)
    # dev99 recordings: their own VOD pipeline (files from Dispatcharr, no provider) + the in-progress HLS proxy;
    # ffmpeg jobs of both count toward one VOD_MAX_JOBS, segments share the VOD tmpfs
    app.state.recvod = dvrplay.RecVod(app.state.dc, app.state.db, vod_tmp / "rec", cfg.port, app.state.dvr.get)
    app.state.recvod.peers, app.state.vod.peers = [app.state.vod], [app.state.recvod]
    # 1.1.2: OpenCL tone-map probe in the background now (~0.3-1 s once), not at the first HDR play
    app.state.tm_warm = asyncio.create_task(zvodmod.tonemap_ok())
    app.state.reclive = dvrplay.RecLive(app.state.dc)
    app.state.tmdb = Tmdb(app.state.dc, app.state.db, cfg.data_dir)
    app.state.catalog = app.state.tmdb.catalog = Catalog(app.state.dc, app.state.db, app.state.tmdb, app.state.vod.busy)
    app.state.series = app.state.tmdb.series = Catalog(app.state.dc, app.state.db, app.state.tmdb, app.state.vod.busy,
                                                       "series")
    app.state.themes = Themes(app.state.db, app.state.tmdb, {"movie": app.state.catalog, "series": app.state.series})
    app.state.themes.start()
    app.state.shows = Shows(app.state.dc, app.state.db, app.state.tmdb, app.state.series)
    app.state.skipdb = skipdb.SkipDb(cfg.data_dir, app.state.tmdb)  # 1.1.3 IntroDB marks (daily dump, own file)
    app.state.skipdb.start()
    app.state.vod.episodes = app.state.shows.play_meta
    app.state.stills = Logos(app.state.dc, cfg.data_dir, "stills", "/api/vod/episodes/{}/image/?kind=movie_image",
                             (300, 169), 75)
    app.state.stats = Stats(app.state, cfg.data_dir, cfg.live_tmp.parent)
    app.state.playback = Playback(app.state.stats)
    if downloads is not None:
        downloads.playback = app.state.playback  # watched titles leave the VOD cache
    app.state.history = History(app.state.playback)
    app.state.shelves = Shelves(app.state)
    app.state.colls = app.state.tmdb.colls = Colls(app.state)
    app.state.search = Search(app.state)
    _quality_setup(app.state)
    app.state.settings = Settings(app.state.db)
    app.state.osubs = zosubs.OSubs(app.state.db, cfg.data_dir)  # dev114 online subtitles (off without a key)
    app.state.trakt = zscrob.Scrobble(app.state.db, app.state)  # dev116 Trakt (off without an app key; idle unlinked)
    app.state.dvr.settings = app.state.settings  # dev104 disk guard thresholds
    app.state.sources = Sources(app.state.dc, app.state.settings, app.state.shows, app.state.vod)
    app.state.sources.limit(None)  # account connection limits: first read in the background
    app.state.shows.rels = app.state.sources._series_rels  # dev128: episodes of the other relations
    app.state.shows.on_eplist = app.state.sources.seed
    app.state.profiles = profiles.Profiles(app.state.db)
    app.state.auth = auth.Auth(app.state.db, app.state.dc.user_login, app.state.dc.user_lookup, cfg.login)
    app.state.devices = devices.Devices(app.state.db, app.state.profiles)
    app.state.devices.settings = app.state.settings  # 1.1-dev7 tvAppApprove (update approval)
    app.state.tvapp = app.state.devices.tvapp = tvapp.Store(cfg.data_dir / "tvapp")  # 1.1-dev4 TV app updates
    # 1.1-dev5: TV app from GitHub Releases (Settings tvAppAuto); first auto check 5 min after boot, then daily
    app.state.helper = zhelper.Helper(app.state.db, app.state.devices, app.state.settings)  # 1.1-dev9 ADB helper
    app.state.tvfetch = tvfetch.Fetcher(app.state.tvapp, app.state.devices, app.state.settings)
    app.state.tvfetch.start()
    # 1.1-dev11 scheduled TV app update (Settings tvAppSchedule): one cheap check every 45 s, once per slot
    app.state.tvsched = tvsched.Scheduler(app.state.db, app.state.devices, app.state.settings, app.state.helper,
                                          tvsched.local_tz())
    app.state.tvsched.start()
    app.state.kids = app.state.hidden.kids = app.state.channels.kids = kids.Kids(app.state.db)
    app.state.kids.prune(set(app.state.auth.meta))
    app.state.certs = Certs(app.state.db, app.state.tmdb, {"movie": app.state.catalog, "series": app.state.series})
    app.state.catalog.certs = app.state.series.certs = app.state.tmdb.certs = app.state.shows.certs = app.state.certs
    try:
        n = app.state.certs.seed()
        if n:
            logging.getLogger("zapp").info("age ratings: %d from cached title answers", n)
    except Exception as e:
        logging.getLogger("zapp").warning("age ratings seed: %s", type(e).__name__)
    if app.state.kids.any_cap():
        app.state.certs.wake()
    app.state.sync = FavSync(app.state.dc, app.state.db, backup_dir=cfg.data_dir / "backups")
    pbk = app.state.playback
    app.state.sync.on_progress = lambda rows: asyncio.to_thread(pbk.set_aerio, rows)  # AerioTV progress, read-only
    _apply_offsets(app.state, app.state.settings.get()["settings"]["epgOffsets"])  # dev91 EPG offsets
    _apply_profile(app.state, app.state.settings.get()["settings"]["channelProfile"], boot=True)  # 1.1
    app.state.dwatch = DWatch(app.state.dc, app.state.db, app.state.channels, app.state.guide, app.state.sync,
                              app.state.sources, {"movie": app.state.catalog, "series": app.state.series})
    app.state.dwatch.start()
    app.state.backstop = Backstop(app.state.db, app.state.dwatch, app.state.shows)
    _remap_setup(app.state)
    app.state.dvrguard = dvrslots.Guard(app.state.dc, app.state.dvr, app.state.live, app.state.sources,
                                        app.state.settings, app.state.channels, app.state.srcinfo)
    app.state.vod.guard = app.state.dvrguard  # dev106: new VOD plays respect a slot held for a starting recording
    app.state.vod.idle = lambda: _quiet_rest(app.state)  # dev136: pre-warm only while nothing else plays
    if downloads is not None:
        downloads.start()
    app.state.dvrguard.start()  # T-90 s watchdog (dev97: asks / defers; dvrGuard off = dry run log)
    st = app.state.stats
    logo_boot = asyncio.create_task(_logo_boot(app.state.channels))
    dbkeep = asyncio.create_task(db.upkeep([(app.state.db, None), (st.conn, st.dblock)], cfg.data_dir / "zapp.db"))
    try:
        yield
    finally:
        dbkeep.cancel()
        zhealth.COUNTERS.flush()
        logo_boot.cancel()
        await app.state.tvfetch.close()
        await app.state.tvsched.close()
        await app.state.logos.close()
        await app.state.dvrguard.close()
        await app.state.dwatch.close()
        await app.state.sports.close()
        await app.state.certs.close()
        await app.state.sync.close()
        await app.state.stats.close()
        await app.state.guide.close()
        await app.state.live.close()
        await app.state.themes.close()
        await app.state.catalog.close()
        await app.state.series.close()
        if downloads is not None:
            await downloads.close()
        await app.state.vod.close()
        await app.state.recvod.close()
        await app.state.skipdb.close()
        await app.state.tmdb.close()
        await app.state.osubs.close()
        await app.state.trakt.close()
        await app.state.dc.close()
        app.state.db.close()


LAYOUT_MAX = zsettings.LAYOUT_MAX
_layout = zsettings.clean_layout


async def dashboard_layout(request):
    """Saved dashboard layout per tab (?tab=server|catalog|svc:<Service>, default server) of the active profile,
    shared by that profile's browsers. GET -> {"layout": ... | null}; PUT stores it; DELETE drops it."""
    conn = request.app.state.db
    h = {"Cache-Control": "no-store"}
    key = zsettings.layout_key(request.query_params.get("tab") or "server")
    if key is None:
        return JSONResponse({"error": "bad tab"}, status_code=400)
    key = profiles.layout_prefix(_pid(request)) + key
    if request.method == "DELETE":  # Settings tab reset: back to the default boxes
        conn.execute("DELETE FROM meta WHERE key=?", (key,))
        conn.commit()
        return JSONResponse({"layout": None}, headers=h)
    if request.method == "PUT":
        raw = await _capped_body(request, LAYOUT_MAX)
        if raw is None:
            return JSONResponse({"error": "too large"}, status_code=413)
        try:
            lay = _layout(json.loads(raw))
        except ValueError:
            lay = None
        if lay is None:
            return JSONResponse({"error": "bad layout"}, status_code=400)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, json.dumps(lay)))
        conn.commit()
        return JSONResponse({"layout": lay}, headers=h)
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    try:
        lay = _layout(json.loads(row[0])) if row else None
    except ValueError:
        lay = None
    return JSONResponse({"layout": lay}, headers=h)


async def settings_get_put(request):
    """Settings tab values, shared by every browser. GET -> {"settings": {...}, "saved": [keys]};
    PUT takes a partial object (known keys only, each validated), answers like GET."""
    s = request.app.state.settings
    h = {"Cache-Control": "no-store"}
    if request.method == "PUT":
        raw = await _capped_body(request, zsettings.MAX_BODY)  # dev105: size check before buffering
        if raw is None:
            return JSONResponse({"error": "too large"}, status_code=413)
        try:
            patch = zsettings.clean(json.loads(raw))
        except ValueError:
            patch = None
        if patch is None:
            return JSONResponse({"error": "bad settings"}, status_code=400)
        if "providerOrder" in patch and hasattr(request.app.state, "vod"):  # next play of a title re-picks
            v = request.app.state.vod
            on = {s.mid for s in list(v.sources.values())}
            v.meta = {k: x for k, x in v.meta.items() if k in on}  # what plays now keeps its source
        out = s.put(patch) if patch else s.get()
        if "epgOffsets" in patch:
            _apply_offsets(request.app.state, out["settings"]["epgOffsets"])
        if ("dvrMinFreeGb" in patch or "dvrWarnFreeGb" in patch) and hasattr(request.app.state, "dvr"):
            request.app.state.dvr.limits_changed()
        if "channelProfile" in patch:
            _apply_profile(request.app.state, out["settings"]["channelProfile"])
        if ("tvAppAuto" in patch or "tvAppRepo" in patch) and getattr(request.app.state, "tvfetch", None) is not None:
            request.app.state.tvfetch.kick()  # 1.1-dev5: re-read the mode now
        if "tvAppSchedule" in patch and getattr(request.app.state, "tvsched", None) is not None:
            request.app.state.tvsched.changed()  # 1.1-dev11: new schedule; a slot already past never fires
        return JSONResponse(out, headers=h)
    return JSONResponse(s.get(), headers=h)


_PROF_TASKS: set = set()


def _apply_profile(st, profile, boot=False):
    """1.1 Settings channelProfile -> the channel list. A change refreshes channels then the guide in the background
    (the PUT answers at once; the old list is served meanwhile), reloads hidden marks and bumps the change rev so
    open browsers / TVs refetch."""
    ch = getattr(st, "channels", None)
    if ch is None:
        return None
    before = ch.profile
    ch.set_profile(profile)
    if boot or ch.profile == before:
        return None

    async def go():
        try:
            await ch.refresh()
            g = getattr(st, "guide", None)
            if g is not None:
                await g.refresh()
        except Exception as e:
            logging.getLogger("zapp").warning("channel profile switch refresh: %s", type(e).__name__)
        h = getattr(st, "hidden", None)
        if h is not None:
            h.reload()
        w = getattr(st, "dwatch", None)
        if w is not None:
            w.rev += 1
    t = asyncio.create_task(go())
    _PROF_TASKS.add(t)
    t.add_done_callback(_PROF_TASKS.discard)
    return t


async def channel_profiles(request):
    """GET /api/settings/channel-profiles (Settings > Server > Channel profile): Dispatcharr's channel profiles
    (id, name, channel count) for the picker, plus the current pick ("all" or an id). Web only (devices.DENY)."""
    st = request.app.state
    cur = st.settings.get()["settings"]["channelProfile"]
    try:
        rows = await st.dc.get_json("/api/channels/profiles/")
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and type(r.get("id")) is int:
            ids = profile_ids(r)
            out.append({"id": r["id"], "name": str(r.get("name") or r["id"]), "count": len(ids) if ids is not None else None})
    out.sort(key=lambda r: (r["name"].lower(), r["id"]))
    return JSONResponse({"profiles": out, "current": cur}, headers={"Cache-Control": "no-store"})


def _apply_offsets(st, offs):
    """dev91: Settings epgOffsets -> the guide (shift once, guide.py) and the reminders' keep-until slack (a
    reminder of a show moved later must not drop when its source-time end passes)."""
    g = getattr(st, "guide", None)
    if g is not None:
        g.set_offsets(offs)
    sy = getattr(st, "sync", None)
    if sy is not None:
        sy.rem_slack = max([0, *offs.values()]) * 60


async def epg_sources(request):
    """GET /api/settings/epg-sources (Settings > EPG time offset): Dispatcharr's EPG sources (id, name, type) with
    their offset in minutes (0 = none). Web only (devices.DENY), names come from Dispatcharr at run time."""
    st = request.app.state
    offs = st.settings.get()["settings"]["epgOffsets"]
    try:
        rows = await st.dc.get_json("/api/epg/sources/")
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    out = [{"id": r["id"], "name": str(r.get("name") or r["id"]), "type": str(r.get("source_type") or ""),
            "offset": offs.get(str(r["id"]), 0)}
           for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict) and isinstance(r.get("id"), int)]
    out.sort(key=lambda r: (r["name"].lower(), r["id"]))
    return JSONResponse({"sources": out, "max": zsettings.OFF_MAX}, headers={"Cache-Control": "no-store"})


async def settings_action(request):
    """POST /api/settings/action/<name>: Data/Server buttons (reindex, tmdb-refill, clear-posters,
    clear-continue, clear-history). 404 for an unknown name."""
    fn = zsettings.ACTIONS.get(request.path_params["name"])
    if fn is None:
        return JSONResponse({"error": "unknown action"}, status_code=404)
    return JSONResponse(await fn(request.app.state, _pid(request)), headers={"Cache-Control": "no-store"})


app = Starlette(
    routes=[
        Route("/api/health", health),
        Route("/api/health/deep", health_deep),
        Route("/api/live/{cid:int}/decode-error", live_decode_error, methods=["POST"]),
        *(Route(p, f, methods=m) for p, f, m in auth.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in devices.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in tvapp.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in tvfetch.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in tvsched.ROUTES),  # 1.1-dev11 POST /api/tvapp/schedule/run
        *(Route(p, f, methods=m) for p, f, m in zhelper.ROUTES),  # 1.1-dev9 ADB helper  # 1.1-dev5 POST /api/tvapp/check
        *(Route(p, f, methods=m) for p, f, m in tvrows.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in state.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in kids.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in profiles.ROUTES),
        *(Route(p, f, methods=m) for p, f, m in zscrob.ROUTES),  # dev116 Trakt
        *(Route(p, f, methods=m) for p, f, m in SOURCE_ROUTES),
        *(Route(p, f, methods=m) for p, f, m in HIDDEN_ROUTES),
        *(Route(p, f, methods=m) for p, f, m in reports.ROUTES),  # dev139 Report a problem
        *(Route(p, f, methods=m) for p, f, m in sports.ROUTES),  # dev140 Live now + score chips
        *(Route(p, f, methods=m) for p, f, m in CHANCOLL_ROUTES),
        Route("/api/stats", stats),
        Route("/api/dvr/recordings", dvr_recordings),
        Route("/api/dvr/status", dvr_status),
        Route("/api/dvr/guard", dvr_guard),
        Route("/api/dvr/guard/check", dvr_guard_check, methods=["POST"]),
        Route("/api/dvr/record", dvr_record, methods=["POST"]),
        Route("/api/dvr/asks", dvr_asks),
        Route("/api/dvr/rules", dvr_rules, methods=["GET", "POST"]),
        Route("/api/dvr/rules/preview", dvr_rule_preview, methods=["POST"]),
        Route("/api/dvr/rules/evaluate", dvr_rule_evaluate, methods=["POST"]),
        Route("/api/dvr/rules/{rid}", dvr_rule_delete, methods=["DELETE"]),
        Route("/api/dvr/asks/{rid:int}", dvr_ask, methods=["POST"]),
        Route("/api/dvr/{rid:int}/stop", dvr_stop, methods=["POST"]),
        Route("/api/dvr/{rid:int}/extend", dvr_extend, methods=["POST"]),
        Route("/api/dvr/{rid:int}/kid", dvr_kid, methods=["PATCH"]),
        Route("/api/dvr/{rid:int}", dvr_delete, methods=["DELETE"]),
        Route("/api/dvr/{rid:int}/info", dvr_info),
        Route("/api/dvr/{rid:int}/play", dvr_play),
        Route("/api/dvr/{rid:int}/hls/live/{name}", dvr_live_seg),
        Route("/api/dvr/{rid:int}/hls/{mode}/{seq:int}.ts", dvr_segment),
        Route("/api/dvr/{rid:int}/subs/{n:int}", dvr_subs),
        Route("/api/dvr/{rid:int}/release", dvr_release, methods=["POST"]),
        Route("/api/dvr/{rid:int}/resume", dvr_resume, methods=["POST"]),
        Route("/api/playback", playback),
        Route("/api/dashboard/layout", dashboard_layout, methods=["GET", "PUT", "DELETE"]),
        Route("/api/settings", settings_get_put, methods=["GET", "PUT"]),
        Route("/api/settings/action/{name}", settings_action, methods=["POST"]),
        Route("/api/settings/epg-sources", epg_sources),
        Route("/api/settings/channel-profiles", channel_profiles),  # 1.1 channel profile picker
        Route("/api/settings/osubs", osubs_key, methods=["GET", "PUT"]),  # dev114 online subtitles key
        Route("/api/channels", channels),
        Route("/api/guide", guide),
        Route("/api/guide/desc", guide_desc),
        Route("/api/favourites", favourites),
        Route("/api/favourites/{cid:int}", favourite, methods=["PUT", "DELETE"]),
        Route("/api/sync", sync_status, methods=["GET", "POST"]),
        Route("/api/sync/mode", sync_mode, methods=["PUT"]),
        Route("/api/sync/parts", sync_parts, methods=["GET", "POST"]),
        Route("/api/vod/remap", vod_remap, methods=["POST"]),
        Route("/api/reminders", reminders, methods=["GET", "POST"]),
        Route("/api/live/{cid:int}/index.m3u8", live_playlist),
        Route("/api/live/{cid:int}/{seq:int}.ts", live_segment),
        Route("/api/live/{cid:int}/release", live_release, methods=["POST"]),
        Route("/api/live/{cid:int}/tracks", live_tracks),
        Route("/api/live/{cid:int}/info", live_info),
        Route("/api/live/{cid:int}/now", live_now),
        Route("/api/live/{cid:int}/source", live_source),
        Route("/api/live/{cid:int}", live_release, methods=["DELETE"]),
        Route("/api/logo/{lid:int}", logo),
        Route("/api/vod/movies", vod_movies),
        Route("/api/vod/movies/row", vod_movies_row),
        Route("/api/vod/series/row", vod_series_row),
        Route("/api/vod/genres", vod_genres),
        Route("/api/vod/categories", vod_categories),
        Route("/api/vod/fill", vod_fill),
        Route("/api/vod/shelf", vod_shelf),
        Route("/api/vod/services", vod_services),
        Route("/api/vod/collection", vod_collection),
        Route("/api/search", search),
        Route("/api/vod/watchlater", vod_later),
        Route("/api/vod/watchlater/ids", vod_later_ids),
        Route("/api/vod/watchlater/{kind}/{id:int}", vod_later_one, methods=["PUT", "DELETE"]),
        Route("/api/vod/liked", vod_liked),
        Route("/api/vod/liked/ids", vod_liked_ids),
        Route("/api/vod/liked/{kind}/{id:int}", vod_liked_one, methods=["PUT", "DELETE"]),
        Route("/api/vod/poster/{lid:int}", vod_poster),
        Route("/api/vod/movies/{mid:int}/info", vod_info),
        Route("/api/vod/movies/{mid:int}/warm", vod_warm, methods=["GET", "DELETE"]),  # dev136 pre-warm
        Route("/api/vod/movies/{mid:int}/marks", vod_marks),  # dev112 skip marks
        Route("/api/vod/movies/{mid:int}/osubs/search", osubs_search),  # dev114 online subtitles
        Route("/api/vod/movies/{mid:int}/osubs/get", osubs_get, methods=["POST"]),
        Route("/api/vod/movies/{mid:int}/osubs/pick", osubs_pick, methods=["PUT"]),
        Route("/api/vod/movies/{mid:int}/osubs/{sid:str}.vtt", osubs_file),
        Route("/api/vod/movies/{mid:int}/details", vod_details),
        Route("/api/vod/person/{tid:int}", vod_person),
        Route("/api/vod/trailer", vod_trailer),
        Route("/api/vod/image/{kind}/{name}", vod_image),
        Route("/api/vod/movies/{mid:int}/play", vod_play),
        Route("/api/vod/movies/{mid:int}/hls/{mode}/{seq:int}.ts", vod_segment),
        Route("/api/vod/movies/{mid:int}/subs/{n:int}", vod_subs),
        Route("/api/vod/movies/{mid:int}/release", vod_release, methods=["POST"]),
        Route("/api/vod/movies/{mid:int}", vod_release, methods=["DELETE"]),
        Route("/api/vod/series", vod_series),
        Route("/api/vod/series/{sid:int}/details", series_details),
        Route("/api/vod/series/{sid:int}/season/{n:int}", series_season),
        Route("/api/vod/series/{sid:int}/refresh", series_refresh, methods=["POST"]),
        Route("/api/vod/still/{eid:int}", vod_still),
        Route("/api/vod/episodes/{eid:int}/info", vod_info),
        Route("/api/vod/episodes/{eid:int}/warm", vod_warm, methods=["GET", "DELETE"]),  # dev136 pre-warm
        Route("/api/vod/episodes/{eid:int}/marks", vod_marks),  # dev112 skip marks
        Route("/api/vod/episodes/{eid:int}/osubs/search", osubs_search),  # dev114 online subtitles
        Route("/api/vod/episodes/{eid:int}/osubs/get", osubs_get, methods=["POST"]),
        Route("/api/vod/episodes/{eid:int}/osubs/pick", osubs_pick, methods=["PUT"]),
        Route("/api/vod/episodes/{eid:int}/osubs/{sid:str}.vtt", osubs_file),
        Route("/api/vod/episodes/{eid:int}/play", vod_play),
        Route("/api/vod/episodes/{eid:int}/hls/{mode}/{seq:int}.ts", vod_segment),
        Route("/api/vod/episodes/{eid:int}/subs/{n:int}", vod_subs),
        Route("/api/vod/episodes/{eid:int}/release", vod_release, methods=["POST"]),
        Route("/api/vod/episodes/{eid:int}", vod_release, methods=["DELETE"]),
        Route("/api/vod/src/{key}", vod_src),
        Route("/api/vod/downloads", vod_downloads),
        Route("/api/vod/cache", vod_cache, methods=["GET", "DELETE"]),
        Route("/api/vod/movies/{mid:int}/download", vod_download, methods=["GET", "POST", "DELETE"]),
        Route("/api/vod/episodes/{eid:int}/download", vod_download, methods=["GET", "POST", "DELETE"]),
        Route("/api/vod/resume", vod_resume, methods=["POST"]),
        Route("/api/vod/played", vod_played),
        Route("/api/vod/continue", vod_continue),
        Route("/api/vod/continue/hide", vod_continue_hide, methods=["POST"]),
        Route("/api/vod/watched", vod_watched, methods=["POST"]),
        Route("/api/history", history_page),
        Route("/api/history/remove", history_remove, methods=["POST"]),
        Route("/api/history/clear", history_clear, methods=["POST"]),
        Route("/{path:path}", spa),
    ],
    lifespan=lifespan,
)


# Gzip JSON and frontend assets, never video segments or images.
_inner = app
_gzip = GZipMiddleware(_inner, minimum_size=1024)
_proxies = edge.Proxies(cfg.trusted_proxies)
_csp = edge.Csp(cfg.dist_dir / "index.html")


async def app(scope, receive, send):  # noqa: F811
    if scope["type"] != "http":
        return await _inner(scope, receive, send)
    path = scope.get("path", "")
    _proxies.apply(scope)
    media = path.startswith("/api/vod/src/") or devices.is_media(path)
    send = edge.secure_send(send, _csp, media)
    if path.startswith("/api/"):
        w = getattr(_inner.state, "dwatch", None)
        if w is not None and not path.startswith("/api/health"):
            w.touch()  # someone uses Zapp: the Dispatcharr change watch runs (dwatch.py)
        # Device token (Bearer, or ?dt= on media URLs): sha256 + dict lookup, works with the lock on or off.
        # WebView apps send it as cookie zapp_dt: a bad cookie is dropped and the web login path runs instead.
        tok, from_cookie = devices.token_src(scope, path)
        did = None
        hp = getattr(_inner.state, "helper", None)
        if hp is not None and zhelper.principal(path):
            # 1.1-dev9 ADB helper token: only these paths; bad tokens counted per IP (429 when over the limit)
            ip, now = (scope.get("client") or ("?",))[0], time.time()
            if hp.blocked(ip, now):
                return await zhelper.too_many(send)
            if tok is not None and not from_cookie:
                if hp.is_token(tok):
                    hp.used(now)
                    scope.setdefault("state", {})["helper"] = True
                    if path == zhelper.APK_PATH:
                        return await _inner(scope, receive, send)  # Range + exact length, never gzip
                    return await _gzip(scope, receive, send)
                dv = getattr(_inner.state, "devices", None)
                if dv is not None and dv.check(tok) is not None:
                    return await devices.reject(send, scope_err=True)  # a TV token: not for helper paths
                hp.bad_token(ip, now)
                return await devices.reject(send)
        if tok is not None:
            dv = getattr(_inner.state, "devices", None)
            did = dv.check(tok) if dv is not None else None
            if did is None:
                if not from_cookie:
                    if hp is not None and hp.is_token(tok):
                        return await devices.reject(send, scope_err=True)  # helper token: helper paths only
                    return await devices.reject(send)  # unknown / revoked: 401 at once
                send = devices.clearing_send(send)
        elif media and (sg := tvrows.signed_of(scope, path)) is not None:
            # External player link (tvrows.py): short-lived, one title, one device; runs as that device
            dv = getattr(_inner.state, "devices", None)
            did = tvrows.check(sg, path, lambda d: d in dv.meta) if dv is not None else None
            if did is None:
                return await devices.reject(send)
        if did is not None:
            if path == "/api/auth/status" and scope.get("method") == "GET":
                dv.seen(did, raw=devices.app_raw(scope))
                return await devices.device_status(send)  # the SPA boots without a login page
            if devices.denied(path, scope.get("method", "GET")):
                return await devices.reject(send, scope_err=True)  # settings, login, pairing, devices: web only
            dv.seen(did, raw=devices.app_raw(scope))
            if devices.streaming(path):
                dv.stream_seen(did)  # 1.1-dev12: helper keepalive never probes a TV that plays through Zapp
            st = scope.setdefault("state", {})
            st["device"] = did
            st["profile"] = dv.profile_of(did)  # the token's profile wins
        else:
            a = getattr(_inner.state, "auth", None)  # Dispatcharr login: session cookie, sha256 + dict lookup
            sid = slocked = None
            if a is not None and a.required and not path.startswith(auth.OPEN) and not path.startswith(
                devices.OPEN
            ):
                sid = a.session(auth.cookie_value(auth.cookie_of(scope)))
                if sid is None:
                    return await auth.deny(send)
                if auth.admin_only(path, scope.get("method", "GET")):
                    if not a.is_admin(sid):
                        return await auth.forbid(send)  # signed in, not a Dispatcharr admin
                    slocked = True
            pr = getattr(_inner.state, "profiles", None)  # active profile: header / cookie + one dict lookup
            if pr is not None:
                st = scope.setdefault("state", {})
                st["profile"], st["chosen"] = pr.resolve(scope)
                st["sid"] = sid
                kd = getattr(_inner.state, "kids", None)
                if kd is not None and (kd.cfg or kd.locks) and sid is not None:
                    p = kd.session_profile(sid, st["profile"], pr)  # a kid-locked session stays on its profile
                    if p != st["profile"]:
                        st["profile"], st["chosen"] = p, True
                if slocked and kd is not None and not kd.pass_ok(("s", sid)):
                    return await kids.pin_needed(send)  # Settings lock: PIN check first
        kd = getattr(_inner.state, "kids", None)
        if kd is not None and kd.cfg and kd.refuse(scope.get("state", {}).get("profile", DEFAULT), path,
                                                  scope.get("method", "GET")):
            return await kids.forbid(send)  # kid profile: not allowed
        if kd is not None and kd.cfg and path.startswith(kidvod.FILTER) and not path.startswith("/api/vod/src/"):
            kp = scope.get("state", {}).get("profile", DEFAULT)
            if kp in kd.cfg and getattr(_inner.state, "certs", None) is not None:
                inner = (lambda s, r, x: _inner(s, r, x)) if media else (lambda s, r, x: _gzip(s, r, x))
                return await kidvod.handle(_inner.state, scope, receive, send, inner)  # kid VOD cap
            if kp in kd.cfg and kidvod._ID.match(path):
                return await kids.forbid(send)  # dev105: no ratings yet = no title (play / sources / info) for kids
    if media or path == tvapp.APK_PATH:  # APK: Range + exact length, never gzip
        return await _inner(scope, receive, send)
    return await _gzip(scope, receive, send)


_DT_Q = re.compile(r"([?&]dt=)[^&#\s]*")


class _NoLiveAccess(logging.Filter):
    """Drop access-log lines for playlist/segment/stats polling; a device token in the query (?dt= on
    recording / VOD play and logo URLs) is blanked, never logged."""

    def filter(self, record):
        args = record.args
        if isinstance(args, tuple) and len(args) > 2 and "st=" in str(args[2]):
            return False  # external player links (tvrows.py): never log the signature
        if not (isinstance(args, tuple) and len(args) > 2):
            return True
        p = str(args[2])
        if p.startswith(("/api/live/", "/api/vod/src/", "/api/stats", "/api/playback", "/api/vod/resume",
                         "/api/vod/played", "/api/vod/continue", "/api/vod/shelf", "/api/vod/collection",
                         "/api/vod/services", "/api/search", "/api/sync", "/api/sports/now",
                         "/api/helper/jobs", "/api/helper/hello", "/api/vod/downloads")) or "/hls/" in p \
                or p.endswith("/download"):  # 1.1-dev9: helper poll + heartbeat
            return False
        if "dt=" in p:
            record.args = args[:2] + (_DT_Q.sub(r"\1-", p),) + args[3:]
        return True


class _NoCutNoise(logging.Filter):
    """A VOD byte stream cut on purpose (seek, stop) ends shorter than its
    Content-Length: h11 raises, uvicorn logs a traceback. Drop just that."""

    def filter(self, record):
        e = record.exc_info[1] if record.exc_info else None
        return not (e is not None and type(e).__name__ == "LocalProtocolError" and "Content-Length" in str(e))


def run():
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    zhealth.setup_file_log(cfg.data_dir)  # dev149: rotating zapp.log on the data volume
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").addFilter(_NoLiveAccess())
    logging.getLogger("uvicorn.error").addFilter(_NoCutNoise())
    if os.environ.get("VOD_DEBUG") == "1":
        logging.getLogger("zapp.vod").setLevel(logging.DEBUG)
    uvicorn.run(app, host="0.0.0.0", port=cfg.port, proxy_headers=False)  # edge.Proxies applies them


if __name__ == "__main__":
    run()
