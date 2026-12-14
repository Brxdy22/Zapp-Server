"""Report a problem (dev139): anyone watching flags a channel (wrong guide / times out / dead stream / wrong logo /
wrong name); a Dispatcharr admin reviews the queue and fixes it at the source (one PATCH on the Dispatcharr
channel), with undo.

Cost: nothing on the hot paths. POST /api/reports makes no Dispatcharr call: the facts (programme on air, last live
error, failed streams, active stream) come from memory (guide.py, live.py, srcinfo.py). /api/sync carries the open
count ("rep", admin web sessions only) from an int kept here, no query per poll. DB work runs in worker threads
(db.run). Dispatcharr is called only by the admin routes (stream list, pickers, apply, undo).

Merge: the same channel + kind still open and updated within MERGE_S counts up (n + 1), no new row, whoever reports.
Undo: the touched channel fields are snapshot before the PATCH (before / after); undo PATCHes "before" back, but
refuses (409 changed) when the channel's current fields are no longer the "after" values (someone else changed
them since), unless forced. Busy answers (429 / 458 / 503 / 509: the provider has no free slot) are never a dead
stream: a stream whose only failures are busy ones cannot be removed (moving it to the bottom is still allowed).
"""
import asyncio
import json
import logging
import time

from starlette.responses import JSONResponse

from . import db as dbm
from .dispatcharr import ajson
from .profiles import DEFAULT, of as _pid

log = logging.getLogger("zapp.reports")

KINDS = ("guide", "timeout", "dead", "logo", "name")
ACTIONS = ("name", "logo", "epg", "stream_bottom", "stream_remove")
BUSY_CODES = frozenset((429, 458, 503, 509))  # provider busy / no free slot: never "dead" (see provider limits)
MERGE_S = 3600  # same channel + kind open and updated within this: merged
RATE_N, RATE_S = 30, 3600  # reports per session / device per window
KEEP_S = 90 * 86400  # rows older than this (last update) are pruned on start
NOTE_MAX = 200
ENG_MAX = 16
BODY_MAX = 2048
APPLY_MAX = 4096
NAME_MAX = 200
URL_MAX = 1000
GUARD_NUM = 5000  # channel numbers from here on belong to other tools (event / music channels): never edited here
LIST_MAX = 500
PICK_MAX = 30
Q_MAX = 100
EPG_TTL = 1800  # s the EPG data list (for the picker) is kept
LOGO_TTL = 60  # s a logo search answer is kept
SRC_FRESH = 300  # s srcinfo's last proxy status still names the active stream
TIMEOUT = 15
_NS = {"Cache-Control": "no-store"}

# Frozen in db.py as V11_TABLES (a shipped migration never changes); kept here for reading only.
FIELDS = "id, pid, src, cid, ch_uuid, kind, note, facts, n, kid, status, action, undo, created, updated, by"


# ---------- pure helpers (tested) ----------
def is_busy(code) -> bool:
    return isinstance(code, int) and not isinstance(code, bool) and code in BUSY_CODES


def teamarr(ch) -> bool:
    """A channel Teamarr made and keeps (it would overwrite a fix made here). Marker, checked read-only against
    Dispatcharr 0.34: Teamarr event channels carry a tvg_id "teamarr-event-<event id>" (also "...-feed-<n>"),
    set by Teamarr itself; no other source uses that prefix. Group names, numbers and the auto_created flag are
    not reliable (groups are per sport, auto_created is false). Zapp's channel list keeps tvg_id (effective), a
    Dispatcharr channel answer has tvg_id / effective_tvg_id."""
    if not isinstance(ch, dict):
        return False
    for k in ("tvg_id", "effective_tvg_id"):
        v = ch.get(k)
        if isinstance(v, str) and v.strip().lower().startswith("teamarr-"):
            return True
    return False


def ch_number(ch):
    if not isinstance(ch, dict):
        return None
    for k in ("number", "effective_channel_number", "channel_number"):
        v = ch.get(k)
        if v is None or isinstance(v, bool):
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def guard_of(ch):
    """None, "teamarr" (fix it in Teamarr) or "num" (number >= GUARD_NUM). Teamarr first: its hint is the useful one."""
    if teamarr(ch):
        return "teamarr"
    n = ch_number(ch)
    if n is not None and n >= GUARD_NUM:
        return "num"
    return None


def busy_only(fails, sid) -> bool:
    """True when stream sid has failures and every one of them was a busy answer."""
    mine = [f for f in fails or () if isinstance(f, dict) and f.get("sid") == sid]
    return bool(mine) and all(f.get("busy") for f in mine)


def stream_ids(x) -> list:
    out = []
    for s in x if isinstance(x, list) else []:
        v = s.get("id") if isinstance(s, dict) else s
        if isinstance(v, int) and not isinstance(v, bool):
            out.append(v)
    return out


def new_streams(streams, sid, action):
    """The channel's stream id list after stream_bottom / stream_remove of sid; None when sid is not in it."""
    if sid not in streams:
        return None
    rest = [s for s in streams if s != sid]
    return rest + [sid] if action == "stream_bottom" else rest


def _posint(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 < v < 2 ** 31


def check_value(action, value):
    """Clean apply value, or None (bad). name: str; logo: {logo_id} | {url}; epg: {epg_data_id}; stream_*:
    {stream_id}."""
    if action == "name":
        v = value.strip() if isinstance(value, str) else ""
        return v if 0 < len(v) <= NAME_MAX else None
    if not isinstance(value, dict):
        return None
    if action == "logo":
        if _posint(value.get("logo_id")):
            return {"logo_id": value["logo_id"]}
        u = value.get("url")
        if isinstance(u, str) and u.strip().lower().startswith(("http://", "https://")) and len(u.strip()) <= URL_MAX:
            return {"url": u.strip()}
        return None
    if action == "epg":
        return {"epg_data_id": value["epg_data_id"]} if _posint(value.get("epg_data_id")) else None
    if action in ("stream_bottom", "stream_remove"):
        return {"stream_id": value["stream_id"]} if _posint(value.get("stream_id")) else None
    return None


def plan(ch: dict, action: str, value) -> tuple:
    """(PATCH body, undo snapshot) for one apply on Dispatcharr channel answer ch. value: checked value, the logo
    already resolved to {"logo_id"}. An auto-created channel (M3U auto sync rewrites its own fields) takes name /
    logo / EPG through its override ({"override": {field: value}}); its streams, like every other channel's, are
    written directly. Snapshot {"mode": "direct"|"override", "before": {...}, "after": {...}}."""
    if action in ("stream_bottom", "stream_remove"):
        cur = stream_ids(ch.get("streams"))
        new = new_streams(cur, value["stream_id"], action)
        if new is None:
            return None, None
        return {"streams": new}, {"mode": "direct", "before": {"streams": cur}, "after": {"streams": new}}
    if action == "name":
        field, v = "name", value
    else:
        field = "logo_id" if action == "logo" else "epg_data_id"
        v = value[field]
    if ch.get("auto_created"):
        ov = ch.get("override") if isinstance(ch.get("override"), dict) else {}
        return ({"override": {field: v}},
                {"mode": "override", "before": {field: ov.get(field)}, "after": {field: v}})
    return {field: v}, {"mode": "direct", "before": {field: ch.get(field)}, "after": {field: v}}


def changed(ch: dict, snap: dict) -> bool:
    """True when channel ch no longer has the values the apply wrote (changed outside since)."""
    if snap.get("mode") == "override":
        ov = ch.get("override") if isinstance(ch.get("override"), dict) else {}
        return any(ov.get(k) != v for k, v in snap["after"].items())
    for k, v in snap["after"].items():
        cur = stream_ids(ch.get(k)) if k == "streams" else ch.get(k)
        if cur != v:
            return True
    return False


def undo_body(snap: dict) -> dict:
    before = dict(snap["before"])
    return {"override": before} if snap.get("mode") == "override" else before


def fail_row(f: dict) -> dict:
    """live.py failure -> report fact {sid, name, code, busy, at}."""
    code = f.get("status") if isinstance(f.get("status"), int) else None
    return {"sid": f.get("sid"), "name": f.get("name"), "code": code,
            "busy": bool(is_busy(code) or f.get("reason") == "busy"), "at": f.get("at")}


def err_text(f) -> str | None:
    if not f:
        return None
    s = f.get("status")
    d = str(f.get("detail") or "").strip()
    t = " ".join(str(x) for x in (s if s else "", d or f.get("reason") or "") if x != "").strip()
    return t[:200] or None


# ---------- store ----------
class Reports:
    def __init__(self, conn, now=None):
        self.conn = conn
        self.lock = asyncio.Lock()  # one write at a time (merge = read + write)
        self.alock = asyncio.Lock()  # one apply / undo at a time: a 2nd never snapshots over the 1st's undo
        self.rate: dict = {}  # (kind, key) -> [times]
        self.epg = None  # (fetched, [(id, name, tvg_id, src name, fold key)])
        self.elock = asyncio.Lock()
        self.logos: dict = {}  # q -> (fetched, items)
        self.tasks: set = set()
        self.prune(now)
        self.open = conn.execute("SELECT COUNT(*) FROM reports WHERE status = 'open'").fetchone()[0]

    def prune(self, now=None) -> int:
        n = self.conn.execute("DELETE FROM reports WHERE updated < ?", ((now or time.time()) - KEEP_S,)).rowcount
        self.conn.commit()
        if n:
            log.info("reports: %d older than 90 days pruned", n)
        return n

    def rate_ok(self, key, now=None) -> bool:
        now = now or time.time()
        lst = [t for t in self.rate.get(key, ()) if now - t < RATE_S]
        if len(lst) >= RATE_N:
            self.rate[key] = lst
            return False
        lst.append(now)
        self.rate[key] = lst
        if len(self.rate) > 2000:
            self.rate = {k: v for k, v in self.rate.items() if v and now - v[-1] < RATE_S}
        return True

    # worker-thread parts (db.run)
    def _add(self, r: dict, now: float):
        c = self.conn
        hit = c.execute("SELECT id, n, kid FROM reports WHERE cid = ? AND kind = ? AND status = 'open' AND "
                        "updated >= ? ORDER BY updated DESC LIMIT 1", (r["cid"], r["kind"], now - MERGE_S)).fetchone()
        if hit:
            rid, n, kid = hit
            c.execute("UPDATE reports SET n = ?, updated = ?, kid = ?, facts = ?, note = COALESCE(?, note), by = ?, "
                      "pid = ?, src = ? WHERE id = ?",
                      (n + 1, now, 1 if (kid and r["kid"]) else 0, r["facts"], r["note"], r["by"], r["pid"], r["src"],
                       rid))
            c.commit()
            return rid, n + 1, True
        cur = c.execute("INSERT INTO reports (pid, src, cid, ch_uuid, kind, note, facts, n, kid, status, created, "
                        "updated, by) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 'open', ?, ?, ?)",
                        (r["pid"], r["src"], r["cid"], r["uuid"], r["kind"], r["note"], r["facts"],
                         1 if r["kid"] else 0, now, now, r["by"]))
        c.commit()
        return cur.lastrowid, 1, False

    def _row(self, rid):
        r = self.conn.execute(f"SELECT {FIELDS} FROM reports WHERE id = ?", (rid,)).fetchone()
        return dict(zip(FIELDS.split(", "), r)) if r else None

    def _rows(self, all_: bool):
        sql = f"SELECT {FIELDS} FROM reports" + ("" if all_ else " WHERE status = 'open'")
        rows = self.conn.execute(sql + " ORDER BY updated DESC LIMIT ?", (LIST_MAX,)).fetchall()
        keys = FIELDS.split(", ")
        return [dict(zip(keys, r)) for r in rows]

    def _set(self, rid, status, action=None, undo=None, keep_undo=True, now=None):
        old = self.conn.execute("SELECT status FROM reports WHERE id = ?", (rid,)).fetchone()
        if not old:
            return None
        if keep_undo:
            self.conn.execute("UPDATE reports SET status = ?, action = COALESCE(?, action), updated = ? WHERE id = ?",
                              (status, action, now or time.time(), rid))
        else:
            self.conn.execute("UPDATE reports SET status = ?, action = ?, undo = ?, updated = ? WHERE id = ?",
                              (status, action, undo, now or time.time(), rid))
        self.conn.commit()
        return old[0]

    # event-loop API
    async def add(self, r: dict, now=None):
        async with self.lock:
            rid, n, merged = await dbm.run(self._add, r, now or time.time())
            if not merged:
                self.open += 1
        return rid, n, merged

    async def row(self, rid):
        return await dbm.run(self._row, rid)

    async def rows(self, all_: bool):
        return await dbm.run(self._rows, all_)

    async def set(self, rid, status, **kw):
        async with self.lock:
            old = await dbm.run(self._set, rid, status, **kw)
            if old == "open" and status != "open":
                self.open = max(0, self.open - 1)
            elif old is not None and old != "open" and status == "open":
                self.open += 1
        return old

    def bg(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t


# ---------- facts (memory only) ----------
def src_of(st, uuid):
    """(stream id, stream name) Dispatcharr plays on channel uuid, from srcinfo's last proxy status (memory), or
    None. Also live.py's hook when a job fails."""
    si = getattr(st, "srcinfo", None)
    if si is None or not uuid:
        return None
    t, ans = si.status
    if not isinstance(ans, dict) or time.monotonic() - t > SRC_FRESH:
        return None
    for ch in ans.get("channels") or ():
        if isinstance(ch, dict) and str(ch.get("channel_id")) == str(uuid):
            sid = ch.get("stream_id")
            try:
                sid = int(sid) if sid is not None else None
            except (TypeError, ValueError):
                sid = None
            name = ch.get("stream_name")
            return sid, (str(name)[:120] if name else None)
    return None


async def facts(st, ch: dict, eng) -> dict:
    cid, uuid = ch["id"], ch.get("uuid")
    out = {"prog": None, "noguide": False, "src": None, "err": None, "busy": False, "fails": [], "eng": eng}
    g = getattr(st, "guide", None)
    if g is not None and g.data:
        out["noguide"] = str(cid) not in g.data
        try:
            p = await g.now_prog(cid, time.time())
            out["prog"] = (p.get("title") or None) if p else None
        except Exception as e:
            log.debug("report facts guide: %s", type(e).__name__)
    s = src_of(st, uuid)
    if s:
        out["src"] = s[1] or (str(s[0]) if s[0] is not None else None)
    lv = getattr(st, "live", None)
    if lv is not None and uuid:
        job = lv.jobs.get(uuid)
        fs = list(lv.fails.get(uuid) or ())
        last = job.fail if job is not None and job.fail else (fs[-1] if fs else None)
        if last:
            out["err"] = err_text(last)
            out["busy"] = fail_row(last)["busy"]
        out["fails"] = [fail_row(f) for f in fs]
    out["ch"] = {"name": ch.get("name"), "num": ch.get("number"), "logo": ch.get("logo_id"), "tvg": ch.get("tvg_id")}
    return out


def _by(st, request, pid, did) -> str:
    if did is not None:
        dv = getattr(st, "devices", None)
        m = dv.meta.get(did) if dv is not None else None
        return f"TV {(m or {}).get('name') or did}"[:80]
    pr = getattr(st, "profiles", None)
    row = pr.rows.get(pid) if pr is not None else None
    return str((row or {}).get("name") or f"Profile {pid}")[:80]


def item(st, r: dict, name=None) -> dict:
    try:
        f = json.loads(r["facts"] or "{}")
    except ValueError:
        f = {}
    saved = f.pop("ch", None) or {}
    chs = getattr(st, "channels", None)
    ch = chs.by_id.get(r["cid"]) if chs is not None else None
    num = ch.get("number") if ch else saved.get("num")
    lid = ch.get("logo_id") if ch else saved.get("logo")
    g = guard_of(ch if ch else {"number": saved.get("num"), "tvg_id": saved.get("tvg")})
    return {"id": r["id"], "cid": r["cid"], "num": num, "name": name or (ch.get("name") if ch else saved.get("name")),
            "logo": f"/api/logo/{lid}" if lid else None, "kind": r["kind"], "note": r["note"], "n": r["n"],
            "kid": bool(r["kid"]), "by": r["by"], "status": r["status"], "action": r["action"],
            "created": int(r["created"] or 0), "updated": int(r["updated"] or 0),
            "facts": {"prog": f.get("prog"), "noguide": bool(f.get("noguide")), "src": f.get("src"),
                      "err": f.get("err"), "busy": bool(f.get("busy")), "fails": f.get("fails") or [],
                      "eng": f.get("eng")},
            "can_undo": r["status"] == "applied" and bool(r["undo"]), "guard": g}


# ---------- access ----------
def admin(request) -> bool:
    """A Dispatcharr admin web session. Never a device token or a kid profile. Login off (LOGIN=off): every browser
    is the admin, as for Settings."""
    s = request.scope.get("state", {})
    if s.get("device") is not None:
        return False
    st = request.app.state
    k = getattr(st, "kids", None)
    if k is not None and k.is_kid(s.get("profile", DEFAULT)):
        return False
    a = getattr(st, "auth", None)
    if a is None or not a.required:
        return True
    sid = s.get("sid")
    return sid is not None and a.is_admin(sid)


def rep_of(request):
    """Open report count for the /api/sync reply, or None (not an admin web session: key left out)."""
    r = getattr(request.app.state, "reports", None)
    return r.open if r is not None and admin(request) else None


def _err(code, status, msg=None):
    return JSONResponse({"error": msg or code, "code": code}, status_code=status, headers=_NS)


def _deny():
    return _err("admin", 403, "admin only")


async def _body(request, limit):
    hd = getattr(request, "headers", None)
    cl = hd.get("content-length") if hd is not None else None
    if cl is not None:
        try:
            if int(cl) > limit:
                return None
        except ValueError:
            return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None
    try:
        return json.loads(bytes(buf)) if buf else {}
    except ValueError:
        return None


# ---------- routes ----------
async def report_post(request):
    """POST {cid, kind, note?, eng?}: any signed-in session, paired TV or kid profile. No Dispatcharr call."""
    st = request.app.state
    rp = st.reports
    d = await _body(request, BODY_MAX)
    if not isinstance(d, dict):
        return _err("bad", 400, "bad body")
    kind, cid = d.get("kind"), d.get("cid")
    if kind not in KINDS:
        return _err("kind", 400, "bad kind")
    chs = getattr(st, "channels", None)
    ch = chs.by_id.get(cid) if chs is not None and _posint(cid) else None
    if ch is None:
        return _err("cid", 404, "unknown channel")
    s = request.scope.get("state", {})
    did, sid, pid = s.get("device"), s.get("sid"), _pid(request)
    k = getattr(st, "kids", None)
    kid = bool(k is not None and k.is_kid(pid))
    if kid and not k.live_ok(pid, ch.get("group_id"), bool(ch.get("adult", False))):
        return _err("cid", 404, "unknown channel")  # a channel outside the kid's groups: as if it did not exist
    key = ("d", did) if did is not None else ("s", sid) if sid is not None else (
        "ip", request.client.host if request.client else "")
    if not rp.rate_ok(key):
        return _err("rate", 429, "too many reports")
    note = d.get("note")
    note = note.strip()[:NOTE_MAX] or None if isinstance(note, str) and not kid and did is None else None
    eng = d.get("eng")
    eng = eng[:ENG_MAX] if isinstance(eng, str) and eng else None
    fx = await facts(st, ch, eng)
    r = {"pid": pid, "src": f"d:{did}" if did is not None else f"s:{sid}" if sid is not None else "",
         "cid": cid, "uuid": ch.get("uuid"), "kind": kind, "note": note, "facts": json.dumps(fx), "kid": kid,
         "by": _by(st, request, pid, did)}
    rid, n, merged = await rp.add(r)
    return JSONResponse({"ok": True, "id": rid, "n": n, "merged": merged}, headers=_NS)


async def reports_route(request):
    if request.method == "POST":
        return await report_post(request)
    if not admin(request):
        return _deny()
    st = request.app.state
    rows = await st.reports.rows(request.query_params.get("st") == "all")
    return JSONResponse({"items": [item(st, r) for r in rows], "open": st.reports.open}, headers=_NS)


async def _channel(st, cid):
    r = await st.dc.get(f"/api/channels/channels/{cid}/", timeout=TIMEOUT)
    if r.status_code != 200:
        raise _Up(f"dispatcharr {r.status_code}")
    return await ajson(r)


class _Up(Exception):
    pass


def _known_fails(st, row) -> list:
    out = []
    lv = getattr(st, "live", None)
    if lv is not None and row.get("ch_uuid"):
        out += [fail_row(f) for f in lv.fails.get(row["ch_uuid"]) or ()]
    try:
        out += json.loads(row["facts"] or "{}").get("fails") or []
    except ValueError:
        pass
    return out


async def streams_route(request):
    """GET /api/reports/{id}/streams: the channel's streams in Dispatcharr order with Zapp's failure facts."""
    if not admin(request):
        return _deny()
    st = request.app.state
    row = await st.reports.row(request.path_params["rid"])
    if row is None:
        return _err("id", 404, "no such report")
    try:
        si = getattr(st, "srcinfo", None)
        hit = si.streams.get(row["cid"]) if si is not None else None
        ids = hit[1] if hit and time.monotonic() - hit[0] < 60 else stream_ids(
            (await _channel(st, row["cid"])).get("streams"))
        rows = []
        if ids:
            r = await st.dc.get("/api/channels/streams/", params={"ids": ",".join(map(str, ids))}, timeout=TIMEOUT)
            if r.status_code != 200:
                raise _Up(f"dispatcharr {r.status_code}")
            j = await ajson(r)
            rows = j if isinstance(j, list) else (j.get("results") or [] if isinstance(j, dict) else [])
    except _Up as e:
        return _err("upstream", 502, str(e))
    except Exception as e:
        return _err("upstream", 502, type(e).__name__)
    by = {s["id"]: s for s in rows if isinstance(s, dict) and isinstance(s.get("id"), int)}
    accts = {}
    src = getattr(st, "sources", None)
    if src is not None:
        try:
            accts = {a["id"]: a["name"] for a in await src.accounts()}
        except Exception:
            accts = {}
    fails = _known_fails(st, row)
    out = []
    for i in ids:
        s = by.get(i) or {}
        mine = [f for f in fails if f.get("sid") == i]
        last = max(mine, key=lambda f: f.get("at") or 0) if mine else None
        a = s.get("m3u_account")
        out.append({"id": i, "name": str(s.get("name") or f"#{i}")[:200],  # never the stream URL
                    "m3u": accts.get(a) or (f"#{a}" if a else None),
                    "fail": {"code": last.get("code"), "busy": bool(last.get("busy")), "at": last.get("at")}
                    if last else None})
    return JSONResponse({"streams": out}, headers=_NS)


def _fold(s) -> str:
    return str(s or "").casefold()


async def _epg_rows(st):
    rp = st.reports
    if rp.epg is not None and time.time() - rp.epg[0] < EPG_TTL:
        return rp.epg[1]
    async with rp.elock:
        if rp.epg is not None and time.time() - rp.epg[0] < EPG_TTL:
            return rp.epg[1]
        data = await st.dc.get_json("/api/epg/epgdata/", timeout=60)
        try:
            srcs = {s["id"]: str(s.get("name") or "") for s in await st.dc.get_json("/api/epg/sources/", timeout=TIMEOUT)
                    if isinstance(s, dict) and "id" in s}  # names only (never URLs / users)
        except Exception:
            srcs = {}
        rows = [(r["id"], str(r.get("name") or ""), str(r.get("tvg_id") or ""), srcs.get(r.get("epg_source")),
                 _fold(r.get("name")) + "\n" + _fold(r.get("tvg_id")))
                for r in data if isinstance(r, dict) and isinstance(r.get("id"), int)] if isinstance(data, list) else []
        rp.epg = (time.time(), rows)
        return rows


async def epg_route(request):
    """GET /api/reports/epg?q=: EPG entries by name / tvg_id (list cached EPG_TTL, searched here)."""
    if not admin(request):
        return _deny()
    q = _fold(request.query_params.get("q", "").strip())[:Q_MAX]
    if not q:
        return JSONResponse({"items": []}, headers=_NS)
    try:
        rows = await _epg_rows(request.app.state)
    except Exception as e:
        return _err("upstream", 502, type(e).__name__)
    hits = [r for r in rows if q in r[4]]
    hits.sort(key=lambda r: (not r[4].startswith(q), len(r[1]), r[1]))
    return JSONResponse({"items": [{"id": r[0], "name": r[1], "tvg_id": r[2], "src": r[3]} for r in hits[:PICK_MAX]]},
                        headers=_NS)


async def logos_route(request):
    """GET /api/reports/logos?q=: Dispatcharr logo search (cached LOGO_TTL per q). url = Zapp's logo URL."""
    if not admin(request):
        return _deny()
    rp = request.app.state.reports
    q = request.query_params.get("q", "").strip()[:Q_MAX]
    if not q:
        return JSONResponse({"items": []}, headers=_NS)
    hit = rp.logos.get(q.casefold())
    if hit and time.time() - hit[0] < LOGO_TTL:
        return JSONResponse({"items": hit[1]}, headers=_NS)
    try:
        j = await request.app.state.dc.get_json("/api/channels/logos/", params={"search": q, "page_size": PICK_MAX},
                                                timeout=TIMEOUT)
    except Exception as e:
        return _err("upstream", 502, type(e).__name__)
    res = j.get("results") if isinstance(j, dict) else j
    items = [{"id": x["id"], "name": str(x.get("name") or "")[:200], "url": f"/api/logo/{x['id']}"}
             for x in res or () if isinstance(x, dict) and _posint(x.get("id"))][:PICK_MAX]
    if len(rp.logos) > 50:
        rp.logos.clear()
    rp.logos[q.casefold()] = (time.time(), items)
    return JSONResponse({"items": items}, headers=_NS)


async def _after_change(st):
    """Channel changed on Dispatcharr: channel list + guide once. Through the change watch when it runs (it also
    tells clients to reload, rev), else directly."""
    w = getattr(st, "dwatch", None)
    try:
        if w is not None and getattr(w, "sigs", None) and await w.check():
            return
    except Exception as e:
        log.debug("report refresh via dwatch: %s", type(e).__name__)
    for part in ("channels", "guide"):
        o = getattr(st, part, None)
        if o is None:
            continue
        try:
            await o.refresh()
        except Exception as e:
            log.warning("report refresh %s: %s", part, type(e).__name__)


async def _patch(st, cid, body):
    r = await st.dc.patch(f"/api/channels/channels/{cid}/", json=body, timeout=TIMEOUT)
    if r.status_code not in (200, 202):
        raise _Up(f"dispatcharr {r.status_code}")
    try:
        return r.json()
    except ValueError:
        return {}


def _shown_name(j):
    if isinstance(j, dict):
        v = j.get("effective_name") or j.get("name")
        return v if isinstance(v, str) else None
    return None


async def apply_route(request):
    """POST /api/reports/{id}/apply {action, value}: one PATCH on the Dispatcharr channel, snapshot kept for undo."""
    if not admin(request):
        return _deny()
    async with request.app.state.reports.alock:  # status read, PATCH and undo snapshot as one step
        return await _apply(request)


async def _apply(request):
    st = request.app.state
    rp = st.reports
    row = await rp.row(request.path_params["rid"])
    if row is None:
        return _err("id", 404, "no such report")
    d = await _body(request, APPLY_MAX)
    action = d.get("action") if isinstance(d, dict) else None
    value = check_value(action, d.get("value")) if action in ACTIONS else None
    if value is None or row["status"] == "applied":
        return _err("bad", 400, "already applied: undo first" if value is not None else "bad action or value")
    cid = row["cid"]
    try:
        ch = await _channel(st, cid)
        g = guard_of(ch)
        if g:
            return _err(f"guard_{g}", 409)
        if action == "stream_remove" and busy_only(_known_fails(st, row), value["stream_id"]):
            return _err("busy_stream", 409, "provider busy, not dead: move it to the bottom instead")
        if action == "logo" and "url" in value:
            r = await st.dc.post("/api/channels/logos/", json={"name": str(ch.get("effective_name") or ch.get("name")
                                                                            or "logo")[:255], "url": value["url"]},
                                 timeout=TIMEOUT)
            if r.status_code not in (200, 201) or not _posint((r.json() or {}).get("id")):
                raise _Up(f"dispatcharr {r.status_code}")
            value = {"logo_id": r.json()["id"]}
        body, snap = plan(ch, action, value)
        if body is None:
            return _err("bad", 400, "stream not on this channel")
        snap.update(cid=cid, at=int(time.time()))
        j = await _patch(st, cid, body)
    except _Up as e:
        return _err("upstream", 502, str(e))
    except Exception as e:
        return _err("upstream", 502, type(e).__name__)
    await rp.set(row["id"], "applied", action=action, undo=json.dumps(snap), keep_undo=False)
    rp.bg(_after_change(st))
    row = await rp.row(row["id"])
    return JSONResponse({"ok": True, "item": item(st, row, _shown_name(j) if action == "name" else None)},
                        headers=_NS)


async def undo_route(request):
    """POST /api/reports/{id}/undo {force?}: PATCH the snapshot back; 409 changed when the channel changed since."""
    if not admin(request):
        return _deny()
    async with request.app.state.reports.alock:
        return await _undo(request)


async def _undo(request):
    st = request.app.state
    rp = st.reports
    row = await rp.row(request.path_params["rid"])
    if row is None:
        return _err("id", 404, "no such report")
    d = await _body(request, 256)
    force = isinstance(d, dict) and d.get("force") is True
    if row["status"] != "applied" or not row["undo"]:
        return _err("bad", 400, "nothing to undo")
    snap = json.loads(row["undo"])
    try:
        ch = await _channel(st, row["cid"])
        if changed(ch, snap) and not force:
            return _err("changed", 409, "channel changed since the fix")
        j = await _patch(st, row["cid"], undo_body(snap))
    except _Up as e:
        return _err("upstream", 502, str(e))
    except Exception as e:
        return _err("upstream", 502, type(e).__name__)
    await rp.set(row["id"], "undone")
    rp.bg(_after_change(st))
    row = await rp.row(row["id"])
    return JSONResponse({"ok": True, "item": item(st, row, _shown_name(j) if row["action"] == "name" else None)},
                        headers=_NS)


async def dismiss_route(request):
    if not admin(request):
        return _deny()
    st = request.app.state
    rid = request.path_params["rid"]
    if await st.reports.set(rid, "dismissed") is None:
        return _err("id", 404, "no such report")
    return JSONResponse({"ok": True, "item": item(st, await st.reports.row(rid))}, headers=_NS)


ROUTES = (("/api/reports", reports_route, ["GET", "POST"]),
          ("/api/reports/epg", epg_route, ["GET"]),
          ("/api/reports/logos", logos_route, ["GET"]),
          ("/api/reports/{rid:int}/streams", streams_route, ["GET"]),
          ("/api/reports/{rid:int}/apply", apply_route, ["POST"]),
          ("/api/reports/{rid:int}/undo", undo_route, ["POST"]),
          ("/api/reports/{rid:int}/dismiss", dismiss_route, ["POST"]))
