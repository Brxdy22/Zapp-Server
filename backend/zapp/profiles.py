"""Profiles (0.5): who is watching. Favourites, watch later, liked, resume points, the play log and dashboard
layouts belong to one profile; the catalog, search, settings, login sessions and devices list are shared.

Table `profiles` (id, name, color, emoji, created). Profile 1 ("Default") always exists and cannot be deleted:
the data from before profiles lives there, and Dispatcharr sync (favourites two-way, progress read-only) only ever
reads / writes profile 1.

Active profile per request (main.app middleware, resolve()): a device token's profile wins; else the
X-Zapp-Profile header, else the zapp_p cookie (the browser's choice, set by the picker); unknown or missing ->
DEFAULT. All rows are held in memory, so this is a header scan + one dict lookup, no DB hit.
Handlers read it with of(request).

GET    /api/profiles              -> {"profiles": [...], "active", "chosen", "default", "max", "device"}
POST   /api/profiles {name, color, emoji}         -> {"profile"}; 400 bad, 409 limit / name taken
PUT    /api/profiles/<id> {name?, color?, emoji?} -> {"profile"}; 404, 400, 409
DELETE /api/profiles/<id>         -> {"deleted", "rows"}; 400 for the default profile. Removes the profile's
       rows everywhere (one transaction); its paired devices move to the default profile.
GET    /api/profiles/prefs        -> {"prefs": {...}} of the active profile (devices too); PUT a partial object
       (known keys only, each validated) -> the same. 0.6-dev93: {"night": off|subtle|balanced|night}. Stored as the
       meta row <layout_prefix>prefs (dropped with the profile); held in memory, also sent with GET /api/profiles
       ("prefs"), so the player knows them without another request. dev110: avOffsetMs (0..500 step 50, audio delay),
       webText (s|m|l|xl), chanOrder ({"fav" | "n:<collection name casefolded>": [uuid, ...]}, custom order).
       dev111: smartRows ([{id, name, kind: movie|series, on, f: {sort, minr, ws, q, c, yf, yt, g, gm, coll}}], <= 12).
       dev112: skipBtn / skipAuto (bool), skipLearn ({"<sid>:<season>": [start, end]} s, <= 200, skipmarks.py).
       1.1.3: skipLearn values are the intro length (int s; old pairs migrated on read), skipJump (30..90 s).
       dev140: sportsFollow (["<provider>:<league>:<ABBR>"], <= 50, sports.py; empty = no game alerts).
       dev141: tvRows ([{"k": "g:<group id>" | "c:<collection id>" | "live"}], <= 3 + live, tvrows.py launcher rows).
Device tokens: GET lists every profile (0.6-dev50: the TV switches with POST /api/profiles/switch, kids.py);
create / edit / delete are 403. Kid profiles, PIN, Settings lock: kids.py.
"""
import asyncio
import json
import logging
import re
import sqlite3
import time

from starlette.responses import JSONResponse

from . import skipmarks, sports
from .reqbody import capped

log = logging.getLogger("zapp.profiles")

SCHEMA = """CREATE TABLE IF NOT EXISTS profiles (id INTEGER PRIMARY KEY, name TEXT NOT NULL, color TEXT,
emoji TEXT, created REAL)"""
DEFAULT = 1
MAX = 10
NAME_MAX = 24
EMOJI_MAX = 8
DEFAULT_COLOR = "#3b82f6"
COOKIE = "zapp_p"
HEADER = b"x-zapp-profile"
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
# per-profile tables (all keyed by profile_id); favourites first: Dispatcharr sync only touches profile 1's rows
TABLES = ("favourites", "watchlater", "liked", "resume", "plays", "hidden_channels", "hidden_groups")
_NS = {"Cache-Control": "no-store"}
# dev93: per-profile player preferences (key -> allowed values, or a cleaner: value -> clean value or None)
AV_MAX = 500  # dev110: A/V sync audio delay, ms (0..500, steps of 50; a WebAudio delay cannot make audio earlier)
AV_STEP = 50
ORDER_KEYS = 32  # dev110: Favourites + 30 collections (+1 spare)
ORDER_ITEMS = 500  # = chancolls.MAX_ITEMS
_ORDER_KEY = re.compile(r"^(fav|n:[^\x00-\x1f\x7f]{1,64})$")  # name lower-cased (may grow a little)
_UUID = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def _av(v):
    ok = type(v) is int and 0 <= v <= AV_MAX and v % AV_STEP == 0
    return v if ok else None


def _order(v):
    """dev110 chanOrder: {"fav" | "n:<collection name, casefolded>": [uuid, ...]} custom channel order."""
    if not isinstance(v, dict) or len(v) > ORDER_KEYS:
        return None
    out = {}
    for k, us in v.items():
        if not isinstance(k, str) or not _ORDER_KEY.match(k) or not isinstance(us, list) or len(us) > ORDER_ITEMS:
            return None
        if not all(isinstance(u, str) and _UUID.match(u) for u in us):
            return None
        if us:
            out[k] = list(dict.fromkeys(us))
    return out


# dev111 smartRows: saved Refine filters shown as rows on the Catalog home ([{id, name, kind, on, f}], list order)
SMART_MAX = 12
SMART_NAME = 40
_SMART_ID = re.compile(r"^[a-z0-9]{1,12}$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
# f: the Movies/Series hash filter keys (frontend vodfilter.js smart*), each with its cleaner; unknown keys dropped
_SORTS = ("relevance", "added", "added_asc", "name", "name_desc", "rating", "rating_asc", "popular", "trending",
          "year", "year_asc")


def _s(n):
    return lambda v: (_CTRL.sub(" ", v).strip()[:n] or None) if isinstance(v, str) else None


def _yr(v):
    return str(v) if isinstance(v, str) and re.fullmatch(r"(18|19|20|21)\d\d", v) else None


def _minr(v):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return v if isinstance(v, str) and 0 < n <= 10 and len(v) <= 4 else None


def _genres(v):
    if not isinstance(v, list):
        return None
    g = [x.strip()[:40] for x in v if isinstance(x, str) and x.strip() and not _CTRL.search(x)][:10]
    return list(dict.fromkeys(g)) or None


SMART_F = {
    "sort": lambda v: v if v in _SORTS else None,
    "minr": _minr,
    "ws": lambda v: v if v in ("unwatched", "progress", "watched") else None,
    "q": _s(100),
    "c": _s(200),
    "yf": _yr,
    "yt": _yr,
    "g": _genres,
    "gm": lambda v: v if v == "any" else None,
    "coll": lambda v: "1" if v == "1" else None,
}


def smart_name(v):
    """Row name: control chars out, spaces folded, 1..SMART_NAME chars, or None."""
    if not isinstance(v, str):
        return None
    n = " ".join(_CTRL.sub(" ", v).split())[:SMART_NAME].strip()
    return n or None


def _smart(v):
    """dev111 smartRows cleaner: rows with a bad id / name / kind are dropped, unknown keys (row and filter) dropped,
    bad filter values dropped, duplicate ids keep the first, capped at SMART_MAX. Only a non-list is refused."""
    if not isinstance(v, list):
        return None
    out, ids = [], set()
    for r in v:
        if not isinstance(r, dict):
            continue
        rid, name, kind = r.get("id"), smart_name(r.get("name")), r.get("kind")
        if not isinstance(rid, str) or not _SMART_ID.match(rid) or rid in ids or not name or kind not in ("movie", "series"):
            continue
        f = {}
        src = r.get("f") if isinstance(r.get("f"), dict) else {}
        for k, fn in SMART_F.items():
            if k in src:
                x = fn(src[k])
                if x is not None:
                    f[k] = x
        if kind == "series":
            f.pop("coll", None)  # series never filter on collections (vodfilter.parseColl)
        if f.get("sort") == "relevance" and not f.get("q"):
            f["sort"] = "popular"  # Best match needs a query
        ids.add(rid)
        out.append({"id": rid, "name": name, "kind": kind, "on": r.get("on") is not False, "f": f})
        if len(out) >= SMART_MAX:
            break
    return out


TVROW = re.compile(r"^(g:\d{1,9}|c:\d{1,9}|live)$")
TVROWS_MAX = 3  # group / collection rows (+ the optional Live now row)


def _tvrows(v):
    """dev141 prefs tvRows: [{"k": "g:<group id>" | "c:<collection id>" | "live"}] in launcher order, <= 3 group /
    collection rows plus an optional live row (dupes dropped), or None. Missing pref = [{"k": "live"}] (tvrows.py)."""
    if not isinstance(v, list) or len(v) > TVROWS_MAX + 1:
        return None
    out, seen = [], set()
    for r in v:
        k = r.get("k") if isinstance(r, dict) and len(r) == 1 else None
        if not isinstance(k, str) or not TVROW.match(k):
            return None
        if k not in seen:
            seen.add(k)
            out.append({"k": k})
    if sum(1 for r in out if r["k"] != "live") > TVROWS_MAX:
        return None
    return out


PREFS = {
    "night": ("off", "subtle", "balanced", "night"),
    "avOffsetMs": _av,  # dev110
    "webText": ("s", "m", "l", "xl"),  # dev110: web text size (TV keeps its own per-device zapp.tvtext)
    "chanOrder": _order,  # dev110
    "smartRows": _smart,  # dev111
    "skipBtn": skipmarks.flag,  # dev112: skip intro / recap / credits buttons (missing = on)
    "skipAuto": skipmarks.flag,  # dev112: auto-skip chapter-marked intros (missing = off)
    "skipLearn": skipmarks.clean_learn,  # dev112: learned intro per series + season
    "skipJump": skipmarks.clean_jump,  # 1.1.3: plain Skip intro jump 30 / 45 / 60 / 75 / 90 s (missing = 60)
    "sportsFollow": sports.clean_follow,  # dev140: followed teams ("<provider>:<league>:<ABBR>", <= 50) = alerts
    "tvRows": _tvrows,  # dev141: TV launcher rows (tvrows.py)
}


def clean_prefs(body):
    """Validated prefs subset of a body (known keys, allowed values), or None when anything is wrong."""
    if not isinstance(body, dict) or not body:
        return None
    out = {}
    for k, v in body.items():
        rule = PREFS.get(k)
        if rule is None:
            return None
        if callable(rule):
            v = rule(v)
            if v is None:
                return None
        elif not isinstance(v, str) or v not in rule:
            return None
        out[k] = v
    return out


def layout_prefix(pid) -> str:
    """meta key prefix of a profile's dashboard layouts: '' for the default profile (the original keys)."""
    return "" if pid == DEFAULT else f"p{pid}/"


def _pid(raw):
    """Profile id from a header / cookie value, or None."""
    if not raw or len(raw) > 12 or not raw.isdigit():
        return None
    return int(raw)


def cookie_pid(cookie: str):
    for part in cookie.split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return _pid(v.strip())
    return None


def clean_meta(body, partial):
    """Validated {name, color, emoji} subset of a body, or an error string."""
    if not isinstance(body, dict):
        return "bad body"
    out = {}
    if "name" in body or not partial:
        n = body.get("name")
        n = " ".join(n.split()) if isinstance(n, str) else ""
        if not n or len(n) > NAME_MAX:
            return "bad name"
        out["name"] = n
    if "color" in body or not partial:
        c = body.get("color", DEFAULT_COLOR)
        if not isinstance(c, str) or not _COLOR.match(c):
            return "bad color"
        out["color"] = c.lower()
    if "emoji" in body or not partial:
        e = body.get("emoji", "")
        e = e.strip() if isinstance(e, str) else None
        if e is None or len(e) > EMOJI_MAX:
            return "bad emoji"
        out["emoji"] = e
    return out


class Profiles:
    def __init__(self, conn):
        self.conn = conn
        conn.execute(SCHEMA)
        if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (DEFAULT,)).fetchone() is None:
            conn.execute("INSERT INTO profiles (id, name, color, emoji, created) VALUES (?, 'Default', ?, '', ?)",
                         (DEFAULT, DEFAULT_COLOR, time.time()))
        conn.commit()
        self.rows = {}  # id -> {"id", "name", "color", "emoji", "created"} (the hot-path dict)
        for i, name, color, emoji, created in conn.execute("SELECT id, name, color, emoji, created FROM profiles"):
            self.rows[i] = {"id": i, "name": name, "color": color or DEFAULT_COLOR, "emoji": emoji or "",
                            "created": created}
        self.prefs = {}  # id -> {"night": ...} (only stored keys); meta "<layout_prefix>prefs"
        try:
            for k, raw in conn.execute("SELECT key, value FROM meta WHERE key = 'prefs' OR key LIKE 'p%/prefs'"):
                pid = DEFAULT if k == "prefs" else _pid(k[1:-6])
                try:
                    v = clean_prefs(json.loads(raw))
                except ValueError:
                    v = None
                if pid in self.rows and v:
                    self.prefs[pid] = v
        except sqlite3.OperationalError:  # no meta table (tests with a bare connection)
            pass

    # ---------- hot path ----------
    def resolve(self, scope):
        """(profile id, chosen) for a request scope without a device token: X-Zapp-Profile, else cookie zapp_p.
        chosen = the request named a profile that exists."""
        cookie = None
        for k, v in scope.get("headers") or ():
            if k == HEADER:
                p = _pid(v.decode("latin-1").strip())
                if p in self.rows:
                    return p, True
            elif k == b"cookie":
                cookie = v
        if cookie is not None and b"zapp_p=" in cookie:
            p = cookie_pid(cookie.decode("latin-1"))
            if p in self.rows:
                return p, True
        return DEFAULT, False

    def valid(self, pid) -> bool:
        return pid in self.rows

    def prefs_of(self, pid) -> dict:
        return dict(self.prefs.get(pid) or {})

    def set_prefs(self, pid, body):
        """Merge a validated partial prefs object into profile pid's -> the new prefs, or None (bad body)."""
        v = clean_prefs(body)
        if v is None or pid not in self.rows:
            return None
        new = {**self.prefs.get(pid, {}), **v}
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                          (layout_prefix(pid) + "prefs", json.dumps(new, separators=(",", ":"))))
        self.conn.commit()
        self.prefs[pid] = new
        return dict(new)

    # ---------- management ----------
    def list(self):
        return [dict(self.rows[i]) for i in sorted(self.rows)]

    def _taken(self, name, skip=None):
        f = name.casefold()
        return any(r["name"].casefold() == f for i, r in self.rows.items() if i != skip)

    def add(self, body):
        """-> (profile, None) | (None, (error, status))."""
        v = clean_meta(body, False)
        if isinstance(v, str):
            return None, (v, 400)
        if len(self.rows) >= MAX:
            return None, (f"profile limit ({MAX}) reached", 409)
        if self._taken(v["name"]):
            return None, ("name taken", 409)
        now = time.time()
        cur = self.conn.execute("INSERT INTO profiles (name, color, emoji, created) VALUES (?, ?, ?, ?)",
                                (v["name"], v["color"], v["emoji"], now))
        self.conn.commit()
        p = self.rows[cur.lastrowid] = {"id": cur.lastrowid, **v, "created": now}
        log.info("profile %s added", p["id"])
        return dict(p), None

    def update(self, pid, body):
        if pid not in self.rows:
            return None, ("no such profile", 404)
        v = clean_meta(body, True)
        if isinstance(v, str):
            return None, (v, 400)
        if "name" in v and self._taken(v["name"], pid):
            return None, ("name taken", 409)
        if v:
            sets = ", ".join(f"{k} = ?" for k in v)
            self.conn.execute(f"UPDATE profiles SET {sets} WHERE id = ?", (*v.values(), pid))
            self.conn.commit()
            self.rows[pid].update(v)
        return dict(self.rows[pid]), None


def delete_rows(conn, pid) -> int:
    """Remove profile pid and all its rows in one transaction (worker thread, stats.conn under stats.dblock).
    Its devices move to the default profile. Returns the number of data rows removed."""
    if pid == DEFAULT:
        raise ValueError("default profile")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        n = 0
        for t in TABLES:
            n += conn.execute(f"DELETE FROM {t} WHERE profile_id = ?", (pid,)).rowcount
        n += conn.execute("DELETE FROM meta WHERE key LIKE ? ESCAPE '\\'", (layout_prefix(pid) + "%",)).rowcount
        try:  # History tombstones (history.py, DB v6)
            n += conn.execute("DELETE FROM history_hidden WHERE profile_id = ?", (pid,)).rowcount
        except sqlite3.OperationalError:
            pass
        try:  # channel collections (chancolls.py, DB v8)
            n += conn.execute("DELETE FROM chan_coll_items WHERE profile_id = ?", (pid,)).rowcount
            n += conn.execute("DELETE FROM chan_colls WHERE profile_id = ?", (pid,)).rowcount
        except sqlite3.OperationalError:
            pass
        from . import kids  # kid config + session locks of pid (meta rows, kids.py)

        n += kids.delete_rows(conn, pid)
        conn.execute("UPDATE devices SET profile_id = ? WHERE profile_id = ?", (DEFAULT, pid))
        conn.execute("DELETE FROM profiles WHERE id = ?", (pid,))
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return n


# ---------- request helpers ----------
def of(request) -> int:
    """The active profile of a request (set by main.app's middleware; DEFAULT outside it, e.g. tests)."""
    return request.scope.get("state", {}).get("profile", DEFAULT)


def scope_param(request):
    """?profile=all|<id> of the Dashboard polls: "all", a valid profile id, else the active profile."""
    k = getattr(request.app.state, "kids", None)
    if k is not None and k.is_kid(of(request)):
        return of(request)  # a kid profile sees only its own activity
    v = request.query_params.get("profile")
    if v == "all":
        return "all"
    p = _pid(v or "")
    pr = getattr(request.app.state, "profiles", None)
    return p if p is not None and pr is not None and pr.valid(p) else of(request)


def _device(request):
    return request.scope.get("state", {}).get("device")


def forget(state, pid):
    """Drop every in-memory copy of profile pid (after a delete or an import into it)."""
    sh = getattr(state, "shelves", None)
    if sh is not None:
        sh.changed(pid)
    pb = getattr(state, "playback", None)
    if pb is not None:
        pb._changed()
    st = getattr(state, "stats", None)
    if st is not None and hasattr(st, "pieces"):
        from .stats import drop

        drop(st.pieces, "use")
        drop(st.pieces, "pb")


async def _body(request):
    raw = await capped(request, 2048)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


async def profiles_route(request):
    pr = request.app.state.profiles
    st = request.scope.get("state", {})
    if request.method == "POST":
        if _device(request) is not None:
            return JSONResponse({"error": "not allowed for devices"}, status_code=403, headers=_NS)
        p, err = pr.add(await _body(request))
        if err:
            return JSONResponse({"error": err[0]}, status_code=err[1], headers=_NS)
        return JSONResponse({"profile": p}, headers=_NS)
    active = st.get("profile", DEFAULT)
    k = getattr(request.app.state, "kids", None)
    extra = k.public() if k is not None else {}
    if k is not None:
        extra["lock"] = active if k.is_kid(active) else None
    tr = getattr(request.app.state, "trakt", None)
    if tr is not None and tr.on and not tr.is_kid(active):  # dev116: 1 app key set, 2 this profile linked (row +
        extra["trakt"] = 2 if tr.linked(active) else 1  # title toggle; nothing asked when absent / 1)
    if _device(request) is not None:  # 0.6-dev50: a TV may switch profiles itself (kid -> other needs the PIN)
        return JSONResponse({"profiles": pr.list(), "active": active, "chosen": True, "default": DEFAULT, "max": MAX,
                             "device": True, "prefs": pr.prefs_of(active), **extra}, headers=_NS)
    return JSONResponse({"profiles": pr.list(), "active": active, "chosen": bool(st.get("chosen")),
                         "default": DEFAULT, "max": MAX, "device": False, "prefs": pr.prefs_of(active), **extra},
                        headers=_NS)


async def prefs_route(request):
    """GET / PUT the active profile's player prefs (any session that may use the profile: browsers and TVs)."""
    pr = request.app.state.profiles
    pid = of(request)
    if request.method == "PUT":
        v = pr.set_prefs(pid, await _body(request))
        if v is None:
            return JSONResponse({"error": "bad prefs"}, status_code=400, headers=_NS)
        return JSONResponse({"prefs": v}, headers=_NS)
    return JSONResponse({"prefs": pr.prefs_of(pid)}, headers=_NS)


async def profile_one(request):
    if _device(request) is not None:
        return JSONResponse({"error": "not allowed for devices"}, status_code=403, headers=_NS)
    s = request.app.state
    pr = s.profiles
    pid = request.path_params["pid"]
    if request.method == "PUT":
        p, err = pr.update(pid, await _body(request))
        if err:
            return JSONResponse({"error": err[0]}, status_code=err[1], headers=_NS)
        return JSONResponse({"profile": p}, headers=_NS)
    if pid == DEFAULT:
        return JSONResponse({"error": "default profile"}, status_code=400, headers=_NS)
    if pid not in pr.rows:
        return JSONResponse({"error": "no such profile"}, status_code=404, headers=_NS)
    stats = s.stats

    def run():
        with stats.dblock:
            return delete_rows(stats.conn, pid)

    n = await asyncio.to_thread(run)
    pr.rows.pop(pid, None)
    pr.prefs.pop(pid, None)
    dv = getattr(s, "devices", None)
    if dv is not None:
        dv.moved(pid, DEFAULT)
    k = getattr(s, "kids", None)
    if k is not None:
        k.dropped(pid)
    forget(s, pid)
    tr = getattr(s, "trakt", None)
    if tr is not None:
        tr.dropped(pid)  # dev116: its Trakt link goes too
    log.info("profile %s deleted (%d rows)", pid, n)
    return JSONResponse({"deleted": pid, "rows": n}, headers=_NS)


ROUTES = (("/api/profiles", profiles_route, ["GET", "POST"]),
          ("/api/profiles/prefs", prefs_route, ["GET", "PUT"]),
          ("/api/profiles/{pid:int}", profile_one, ["PUT", "DELETE"]))
