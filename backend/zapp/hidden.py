"""Hidden channels and groups, per profile. /api/channels leaves them out for that profile, so the guide, rails,
search, recents, CH+/- and the multiview picker (all built on that list) never show them, and lists get
smaller, not slower. Settings > Hidden lists them to unhide. A hide that would leave no channel is refused.
A channel Dispatcharr makes again under a new id keeps its mark (channels.py chan_keys remap)."""
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from .body import Body
from .profiles import of as _pid

SCHEMA = """
CREATE TABLE IF NOT EXISTS hidden_channels (profile_id INTEGER NOT NULL, channel_id INTEGER NOT NULL,
  PRIMARY KEY (profile_id, channel_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS hidden_groups (profile_id INTEGER NOT NULL, group_id INTEGER NOT NULL,
  PRIMARY KEY (profile_id, group_id)) WITHOUT ROWID;
"""
MAX = 5000  # marks per profile and kind


def visible(data: dict, hc: set, hg: set, allow=None) -> dict:
    """The channel list without hidden channels / groups (groups left with no channel drop too). Same object
    when nothing is hidden. allow: a kid profile's live group ids (kids.py), only those stay, and never a channel
    Dispatcharr flags adult (dev65: the live rating cap; Dispatcharr's EPG carries no programme ratings)."""
    if not hc and not hg and allow is None:
        return data
    ch = [c for c in data["channels"] if c["id"] not in hc and c.get("group_id") not in hg
          and (allow is None or (c.get("group_id") in allow and not c.get("adult")))]
    used = {c.get("group_id") for c in ch}
    return {**data, "channels": ch, "groups": [g for g in data["groups"] if g["id"] in used]}


def empties(chans: list, hc: set, hg: set) -> bool:
    """True when these marks would hide every channel (refused, else the guide is empty with no way back)."""
    return bool(chans) and all(c["id"] in hc or c.get("group_id") in hg for c in chans)


class Hidden:
    def __init__(self, conn):
        self.conn = conn
        self.cache: dict = {}  # pid -> (channel ids, group ids)
        self.memo: dict = {}  # pid -> (data, marks, Body)
        self.kids = None  # kids.Kids: a kid profile's allowed live groups

    def marks(self, pid) -> tuple:
        m = self.cache.get(pid)
        if m is None:
            hc = {r[0] for r in self.conn.execute("SELECT channel_id FROM hidden_channels WHERE profile_id = ?", (pid,))}
            hg = {r[0] for r in self.conn.execute("SELECT group_id FROM hidden_groups WHERE profile_id = ?", (pid,))}
            m = self.cache[pid] = (frozenset(hc), frozenset(hg))
        return m

    def reload(self):
        """Marks changed outside (state import, channel id remap): read again on next use."""
        self.cache.clear()
        self.memo.clear()

    def _hit(self, data, pid):
        m = self.marks(pid)
        allow = self.kids.allow.get(pid) if self.kids is not None else None
        if not m[0] and not m[1] and allow is None:
            return None
        hit = self.memo.get(pid)
        if not (hit and hit[0] is data and hit[1] is m and hit[4] is allow):
            if len(self.memo) > 50:
                self.memo.clear()
            hit = self.memo[pid] = [data, m, visible(data, m[0], m[1], allow), None, allow]
        return hit

    def view(self, data, pid) -> dict:
        """The profile's visible list (one object per channel refresh and marks change: callers may cache on it)."""
        if not data:
            return data
        hit = self._hit(data, pid)
        return data if hit is None else hit[2]

    def body(self, data, pid) -> Body | None:
        """Body of the profile's visible list, or None when nothing is hidden (the shared body serves)."""
        hit = self._hit(data, pid)
        if hit is None:
            return None
        if hit[3] is None:
            hit[3] = Body(hit[2])
        return hit[3]

    def set(self, pid, kind, xid, on: bool, chans: list) -> bool:
        """Hide / unhide one channel ("channel") or group ("group"). False: refused (would hide everything)."""
        table, col = ("hidden_channels", "channel_id") if kind == "channel" else ("hidden_groups", "group_id")
        hc, hg = self.marks(pid)
        if on:
            nc, ng = (hc | {xid}, hg) if kind == "channel" else (hc, hg | {xid})
            if empties(chans, nc, ng) or len(nc) > MAX or len(ng) > MAX:
                return False
            self.conn.execute(f"INSERT OR IGNORE INTO {table} (profile_id, {col}) VALUES (?, ?)", (pid, xid))
        else:
            self.conn.execute(f"DELETE FROM {table} WHERE profile_id = ? AND {col} = ?", (pid, xid))
        self.conn.commit()
        self.cache.pop(pid, None)
        self.memo.pop(pid, None)
        return True


# ---------- routes ----------
async def hidden_route(request):
    """GET: the profile's hidden channels and groups, full rows (name, number, logo) for the unhide page."""
    st = request.app.state
    pid = _pid(request)
    hc, hg = st.hidden.marks(pid)
    try:
        data = await st.channels.get()
    except Exception:
        data = st.channels.data or {"channels": [], "groups": []}
    gname = {g["id"]: g["name"] for g in data["groups"]}
    out = {"channels": [{k: c.get(k) for k in ("id", "name", "number", "logo_id", "group_id")}
                        for c in data["channels"] if c["id"] in hc],
           "groups": [{"id": g, "name": gname.get(g) or f"#{g}",
                       "count": sum(1 for c in data["channels"] if c.get("group_id") == g)} for g in sorted(hg)],
           # marks of channels Dispatcharr lists no more (1.1: one only outside the channel profile is not gone)
           "gone": len(hc - {c["id"] for c in data["channels"]} - (getattr(st.channels, "all_ids", None) or set()))}
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


async def hide_route(request):
    """PUT = hide, DELETE = unhide /api/hidden/{channel|group}/{id}. 409 when the hide would leave nothing."""
    st = request.app.state
    kind = request.path_params["kind"]
    if kind not in ("channel", "group"):
        raise HTTPException(404)
    try:
        data = await st.channels.get()
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    ok = st.hidden.set(_pid(request), kind, request.path_params["xid"], request.method == "PUT", data["channels"])
    if not ok:
        return JSONResponse({"error": "would hide every channel", "reason": "all"}, status_code=409)
    return Response(status_code=204)


ROUTES = (("/api/hidden", hidden_route, ["GET"]),
          ("/api/hidden/{kind}/{xid:int}", hide_route, ["PUT", "DELETE"]))


def export_marks(conn, pid) -> dict:
    return {"channels": [r[0] for r in conn.execute(
                "SELECT channel_id FROM hidden_channels WHERE profile_id = ? ORDER BY channel_id", (pid,))],
            "groups": [r[0] for r in conn.execute(
                "SELECT group_id FROM hidden_groups WHERE profile_id = ? ORDER BY group_id", (pid,))]}


def clean_marks(x) -> dict | None:
    """A backup file's hidden marks, or None (missing: older file). Raises ValueError when malformed."""
    if x is None:
        return None
    if not isinstance(x, dict):
        raise ValueError("bad hidden")
    out = {}
    for k in ("channels", "groups"):
        v = x.get(k, [])
        if not isinstance(v, list) or len(v) > MAX or not all(type(i) is int and 0 < i < 2 ** 31 for i in v):
            raise ValueError("bad hidden")
        out[k] = sorted(set(v))
    return out


def apply_marks(conn, pid, marks, replace: bool):
    if marks is None:
        return
    if replace:
        conn.execute("DELETE FROM hidden_channels WHERE profile_id = ?", (pid,))
        conn.execute("DELETE FROM hidden_groups WHERE profile_id = ?", (pid,))
    conn.executemany("INSERT OR IGNORE INTO hidden_channels (profile_id, channel_id) VALUES (?, ?)",
                     [(pid, i) for i in marks["channels"]])
    conn.executemany("INSERT OR IGNORE INTO hidden_groups (profile_id, group_id) VALUES (?, ?)",
                     [(pid, i) for i in marks["groups"]])

