"""Named channel collections per profile (dev59): custom channel groups shown as filter pills on the Live guide.

Keyed by the Dispatcharr channel uuid (never name / number / id: those change). A uuid Dispatcharr lists no more
stays in the table, so the channel is back in its collections when it returns ("gone" counts it). Per profile
(main and kids profile shared by every TV), never per device. Zapp only: Dispatcharr has no per-user lists.

GET    /api/chancolls                       -> {"colls": [{id, name, uuids, gone}], "max": {...}}
       uuids: only channels of the profile's visible list (hidden out; kid profile: its allowed groups), guide
       order. A collection never widens what a profile sees.
POST   /api/chancolls {name}                -> {id, name}   create (400 bad name, 409 duplicate / limit)
PATCH  /api/chancolls/{id} {name}           -> rename
DELETE /api/chancolls/{id}
PUT    /api/chancolls/order {ids}           -> reorder (ids not listed keep their order after)
PUT    /api/chancolls/{id}/ch/{uuid}        -> add a channel: 404 not in the profile's list, 403 kid: outside
                                               its groups, 409 full
DELETE /api/chancolls/{id}/ch/{uuid}        -> remove (also a gone uuid)
"""
import json
import re

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from .profiles import of as _pid
from .reqbody import capped

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS chan_colls (profile_id INTEGER NOT NULL, coll_id INTEGER NOT NULL, "
    "name TEXT NOT NULL, pos INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (profile_id, coll_id)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS chan_coll_items (profile_id INTEGER NOT NULL, coll_id INTEGER NOT NULL, "
    "uuid TEXT NOT NULL, pos INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (profile_id, coll_id, uuid)) WITHOUT ROWID",
)
MAX_COLLS = 30
MAX_ITEMS = 500
NAME_MAX = 32
UUID_MAX = 64
BODY_MAX = 64 * 1024  # bytes: an order of MAX_ITEMS uuids fits with room
_BAD = re.compile(r"[\x00-\x1f\x7f]")
_UUID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
NS = {"Cache-Control": "no-store"}


class Refused(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status, self.reason = status, reason


def clean_name(v) -> str:
    if not isinstance(v, str):
        raise Refused(400, "name")
    v = " ".join(v.split())
    if not v or len(v) > NAME_MAX or _BAD.search(v):
        raise Refused(400, "name")
    return v


def ok_uuid(u) -> bool:
    return isinstance(u, str) and bool(_UUID.match(u))


class ChanColls:
    def __init__(self, conn):
        self.conn = conn
        self.cache: dict = {}  # pid -> [(coll_id, name, [uuids in pos order])] in pos order
        self.rank: tuple = (None, None)  # (view, {uuid: guide index}) of the last view

    # ---------- reads ----------
    def rows(self, pid) -> list:
        r = self.cache.get(pid)
        if r is None:
            items: dict = {}
            for cid, u in self.conn.execute("SELECT coll_id, uuid FROM chan_coll_items WHERE profile_id = ? "
                                            "ORDER BY coll_id, pos, uuid", (pid,)):
                items.setdefault(cid, []).append(u)
            r = self.cache[pid] = [(cid, name, items.get(cid, [])) for cid, name in self.conn.execute(
                "SELECT coll_id, name FROM chan_colls WHERE profile_id = ? ORDER BY pos, coll_id", (pid,))]
        return r

    def reload(self):
        self.cache.clear()

    def _order(self, view) -> dict:
        if self.rank[0] is not view:
            self.rank = (view, {c.get("uuid"): i for i, c in enumerate(view["channels"]) if c.get("uuid")})
        return self.rank[1]

    def listing(self, pid, view, all_uuids) -> list:
        """The profile's collections against its visible list `view`; all_uuids: every uuid Dispatcharr lists
        (gone = in no list at all, so a hidden / kid-blocked channel is not "gone")."""
        idx = self._order(view)
        out = []
        for cid, name, us in self.rows(pid):
            vis = sorted((u for u in us if u in idx), key=idx.__getitem__)
            out.append({"id": cid, "name": name, "uuids": vis, "gone": sum(1 for u in us if u not in all_uuids)})
        return out

    # ---------- writes ----------
    def _done(self, pid):
        self.conn.commit()
        self.cache.pop(pid, None)

    def _has(self, pid, cid) -> bool:
        return any(c[0] == cid for c in self.rows(pid))

    def _dupe(self, pid, name, but=None) -> bool:
        k = name.casefold()
        return any(n.casefold() == k and c != but for c, n, _ in self.rows(pid))

    def create(self, pid, name) -> int:
        name = clean_name(name)
        rows = self.rows(pid)
        if len(rows) >= MAX_COLLS:
            raise Refused(409, "limit")
        if self._dupe(pid, name):
            raise Refused(409, "exists")
        cid = self.conn.execute("SELECT COALESCE(MAX(coll_id), 0) + 1 FROM chan_colls WHERE profile_id = ?",
                                (pid,)).fetchone()[0]
        pos = self.conn.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM chan_colls WHERE profile_id = ?",
                                (pid,)).fetchone()[0]
        self.conn.execute("INSERT INTO chan_colls (profile_id, coll_id, name, pos) VALUES (?, ?, ?, ?)",
                          (pid, cid, name, pos))
        self._done(pid)
        return cid

    def rename(self, pid, cid, name) -> str:
        name = clean_name(name)
        if not self._has(pid, cid):
            raise Refused(404, "collection")
        if self._dupe(pid, name, cid):
            raise Refused(409, "exists")
        self.conn.execute("UPDATE chan_colls SET name = ? WHERE profile_id = ? AND coll_id = ?", (name, pid, cid))
        self._done(pid)
        return name

    def delete(self, pid, cid):
        if not self._has(pid, cid):
            raise Refused(404, "collection")
        self.conn.execute("DELETE FROM chan_coll_items WHERE profile_id = ? AND coll_id = ?", (pid, cid))
        self.conn.execute("DELETE FROM chan_colls WHERE profile_id = ? AND coll_id = ?", (pid, cid))
        self._done(pid)

    def order(self, pid, ids):
        if not isinstance(ids, list) or len(ids) > MAX_COLLS * 2 or not all(type(i) is int for i in ids):
            raise Refused(400, "ids")
        have = [c[0] for c in self.rows(pid)]
        seq = [i for i in dict.fromkeys(ids) if i in have] + [i for i in have if i not in ids]
        self.conn.executemany("UPDATE chan_colls SET pos = ? WHERE profile_id = ? AND coll_id = ?",
                              [(n, pid, cid) for n, cid in enumerate(seq)])
        self._done(pid)
        return seq

    def add(self, pid, cid, uuid):
        """The caller checked the channel may be in this profile's list (route: _check)."""
        row = next((c for c in self.rows(pid) if c[0] == cid), None)
        if row is None:
            raise Refused(404, "collection")
        if uuid in row[2]:
            return
        if len(row[2]) >= MAX_ITEMS:
            raise Refused(409, "full")
        pos = self.conn.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM chan_coll_items WHERE profile_id = ? "
                                "AND coll_id = ?", (pid, cid)).fetchone()[0]
        self.conn.execute("INSERT OR IGNORE INTO chan_coll_items (profile_id, coll_id, uuid, pos) VALUES (?, ?, ?, ?)",
                          (pid, cid, uuid, pos))
        self._done(pid)

    def remove(self, pid, cid, uuid):
        if not self._has(pid, cid):
            raise Refused(404, "collection")
        self.conn.execute("DELETE FROM chan_coll_items WHERE profile_id = ? AND coll_id = ? AND uuid = ?",
                          (pid, cid, uuid))
        self._done(pid)


# ---------- routes ----------
def _err(e: Refused):
    return JSONResponse({"error": e.reason, "reason": e.reason}, status_code=e.status, headers=NS)


async def _lists(st, pid):
    data = await st.channels.get()
    return data, st.hidden.view(data, pid)


async def _json(request):
    try:
        raw = await capped(request, BODY_MAX)
        b = json.loads(raw) if raw is not None else None
    except Exception:
        b = None
    if not isinstance(b, dict):
        raise Refused(400, "body")
    return b


async def list_route(request):
    st = request.app.state
    pid = _pid(request)
    try:
        data, view = await _lists(st, pid)
    except Exception:
        data = st.channels.data or {"channels": [], "groups": []}
        view = st.hidden.view(data, pid) if data["channels"] else data
    allu = {c.get("uuid") for c in data["channels"]}
    out = {"colls": st.chancolls.listing(pid, view, allu), "max": {"colls": MAX_COLLS, "items": MAX_ITEMS,
                                                                   "name": NAME_MAX}}
    return JSONResponse(out, headers=NS)


async def create_route(request):
    st = request.app.state
    try:
        b = await _json(request)
        cid = st.chancolls.create(_pid(request), b.get("name"))
    except Refused as e:
        return _err(e)
    name = next(n for c, n, _ in st.chancolls.rows(_pid(request)) if c == cid)
    return JSONResponse({"id": cid, "name": name}, status_code=201, headers=NS)


async def one_route(request):
    st = request.app.state
    pid, cid = _pid(request), request.path_params["cid"]
    try:
        if request.method == "DELETE":
            st.chancolls.delete(pid, cid)
            return Response(status_code=204)
        b = await _json(request)
        return JSONResponse({"id": cid, "name": st.chancolls.rename(pid, cid, b.get("name"))}, headers=NS)
    except Refused as e:
        return _err(e)


async def order_route(request):
    st = request.app.state
    try:
        b = await _json(request)
        return JSONResponse({"ids": st.chancolls.order(_pid(request), b.get("ids"))}, headers=NS)
    except Refused as e:
        return _err(e)


def check(data, view, uuid, kid_ok):
    """May this channel go into the profile's collection? Raises Refused. kid_ok(group_id) -> bool."""
    ch = next((c for c in data["channels"] if c.get("uuid") == uuid), None)
    if ch is None:
        raise Refused(404, "channel")
    if not kid_ok(ch.get("group_id")):
        raise Refused(403, "kid")
    if view is not data and not any(c.get("uuid") == uuid for c in view["channels"]):
        raise Refused(404, "channel")  # hidden for this profile


async def item_route(request):
    st = request.app.state
    pid, cid, uuid = _pid(request), request.path_params["cid"], request.path_params["uuid"]
    if not ok_uuid(uuid):
        raise HTTPException(404)
    try:
        if request.method == "DELETE":
            st.chancolls.remove(pid, cid, uuid)
            return Response(status_code=204)
        try:
            data, view = await _lists(st, pid)
        except Exception:
            return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
        k = getattr(st, "kids", None)
        check(data, view, uuid, (lambda g: k.live_ok(pid, g)) if k is not None else (lambda g: True))
        st.chancolls.add(pid, cid, uuid)
        return Response(status_code=204)
    except Refused as e:
        return _err(e)


ROUTES = (("/api/chancolls", list_route, ["GET"]),
          ("/api/chancolls", create_route, ["POST"]),
          ("/api/chancolls/order", order_route, ["PUT"]),
          ("/api/chancolls/{cid:int}", one_route, ["PATCH", "DELETE"]),
          ("/api/chancolls/{cid:int}/ch/{uuid}", item_route, ["PUT", "DELETE"]))


# ---------- backup (state.py) ----------
def export_colls(conn, pid) -> list:
    items: dict = {}
    for cid, u in conn.execute("SELECT coll_id, uuid FROM chan_coll_items WHERE profile_id = ? "
                               "ORDER BY coll_id, pos, uuid", (pid,)):
        items.setdefault(cid, []).append(u)
    return [{"name": n, "uuids": items.get(cid, [])} for cid, n in conn.execute(
        "SELECT coll_id, name FROM chan_colls WHERE profile_id = ? ORDER BY pos, coll_id", (pid,))]


def clean_colls(x) -> list | None:
    """A backup file's collections, or None (missing: older file). Raises ValueError when malformed."""
    if x is None:
        return None
    if not isinstance(x, list) or len(x) > MAX_COLLS:
        raise ValueError("bad collections")
    out, seen = [], set()
    for c in x:
        if not isinstance(c, dict):
            raise ValueError("bad collections")
        try:
            name = clean_name(c.get("name"))
        except Refused:
            raise ValueError("bad collections")
        us = c.get("uuids", [])
        if not isinstance(us, list) or len(us) > MAX_ITEMS or not all(ok_uuid(u) for u in us):
            raise ValueError("bad collections")
        if name.casefold() in seen:
            continue
        seen.add(name.casefold())
        out.append({"name": name, "uuids": list(dict.fromkeys(us))})
    return out


def apply_colls(conn, pid, colls, replace: bool):
    """Merge: a collection of the same name (case-insensitive) gets the file's uuids added; new names are
    created up to the limit. Replace: the profile's collections become the file's."""
    if colls is None:
        return
    if replace:
        conn.execute("DELETE FROM chan_coll_items WHERE profile_id = ?", (pid,))
        conn.execute("DELETE FROM chan_colls WHERE profile_id = ?", (pid,))
    have = {n.casefold(): cid for cid, n in conn.execute(
        "SELECT coll_id, name FROM chan_colls WHERE profile_id = ?", (pid,))}
    nxt, pos = conn.execute("SELECT COALESCE(MAX(coll_id), 0) + 1, COALESCE(MAX(pos), -1) + 1 FROM chan_colls "
                            "WHERE profile_id = ?", (pid,)).fetchone()
    for c in colls:
        cid = have.get(c["name"].casefold())
        if cid is None:
            if len(have) >= MAX_COLLS:
                continue
            cid, nxt, pos = nxt, nxt + 1, pos + 1
            conn.execute("INSERT INTO chan_colls (profile_id, coll_id, name, pos) VALUES (?, ?, ?, ?)",
                         (pid, cid, c["name"], pos - 1))
            have[c["name"].casefold()] = cid
        old = {r[0] for r in conn.execute("SELECT uuid FROM chan_coll_items WHERE profile_id = ? AND coll_id = ?",
                                          (pid, cid))}
        base = conn.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM chan_coll_items WHERE profile_id = ? AND "
                            "coll_id = ?", (pid, cid)).fetchone()[0]
        new = [u for u in c["uuids"] if u not in old][:max(0, MAX_ITEMS - len(old))]
        conn.executemany("INSERT INTO chan_coll_items (profile_id, coll_id, uuid, pos) VALUES (?, ?, ?, ?)",
                         [(pid, cid, u, base + i) for i, u in enumerate(new)])
