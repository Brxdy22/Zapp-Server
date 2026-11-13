"""State export / import (Settings > Data): the user's own data as one JSON file.

In the file: favourites (ordered channel ids), watch later, liked, Zapp resume points, settings, dashboard
layouts. Never in it: the PIN hash, the cookie secret, device tokens, the play log, AerioTV progress, caches.

GET  /api/state/export          -> the file (attachment).
POST /api/state/import?mode=merge|replace[&dry=1]
                                -> {"counts": {...}, "exported", "zapp", "mode"[, "applied": true]}.
     dry=1 only validates and counts (the preview). The real import is one transaction (all or nothing).
PIN session required when the lock is on (main.app middleware); device tokens are refused (devices.DENY).
"""
import asyncio
import json
import math
import time

from starlette.responses import JSONResponse, Response

from . import __version__
from . import settings as zsettings
from .settings import clean_layout, layout_key

FORMAT = "zapp-state"
VERSION = 1  # file format version; bump on a breaking change, keep reading older ones
MAX_BODY = 4 * 1024 * 1024
MAX_ROWS = 5000  # per list
KINDS = ("movie", "series")
RESUME_KINDS = ("movie", "episode")
LATER_MAX = 500  # shelves.LATER_MAX
NC = {"Cache-Control": "no-store"}


class Bad(ValueError):
    pass


def _id(x) -> bool:
    return type(x) is int and 0 < x < 2 ** 53


def _num(x) -> bool:
    return type(x) in (int, float) and math.isfinite(x)


def _ts(x, now):
    return float(x) if _num(x) and 0 <= x <= now + 86400 else now


# ---------- export ----------
def export(conn) -> dict:
    """The whole file as a dict. `conn` must be used by this thread only (stats.conn under stats.dblock)."""
    q = lambda sql: conn.execute(sql).fetchall()  # noqa: E731
    data = {
        "favourites": [r[0] for r in q("SELECT channel_id FROM favourites ORDER BY pos, channel_id")],
        "watchlater": [{"kind": k, "id": i, "added": a}
                       for k, i, a in q("SELECT kind, id, added FROM watchlater ORDER BY added DESC, id DESC")],
        "liked": [{"kind": k, "id": i, "added": a}
                  for k, i, a in q("SELECT kind, id, added FROM liked ORDER BY added DESC, id DESC")],
        "resume": [{"kind": k, "id": i, "sid": s, "name": n, "pos": p, "dur": d, "updated": u}
                   for k, i, s, n, p, d, u in q("SELECT kind, item, sid, name, pos, dur, updated FROM resume "
                                                "ORDER BY updated DESC")],
        "settings": {},
        "layouts": {},
    }
    for k, raw in q("SELECT key, value FROM settings"):
        try:
            v = json.loads(raw)
        except ValueError:
            continue
        if zsettings.clean({k: v}) == {k: v}:
            data["settings"][k] = v
    for k, raw in q("SELECT key, value FROM meta WHERE key = 'dashboard.layout' OR key LIKE 'dashboard.layout.%'"):
        try:
            lay = clean_layout(json.loads(raw))
        except ValueError:
            lay = None
        tab = layout_tab(k)
        if lay is not None and tab:
            data["layouts"][tab] = lay
    return {"format": FORMAT, "version": VERSION, "zapp": __version__, "exported": time.time(), "data": data}


def layout_tab(key: str):
    if key == "dashboard.layout":
        return "server"
    return key[len("dashboard.layout."):] if key.startswith("dashboard.layout.") else None


# ---------- import ----------
def parse(raw: bytes) -> dict:
    """Validate a file: {"meta": {...}, "data": clean lists/dicts}. Raises Bad. Bad rows are a Bad file,
    unknown top-level / data keys are ignored (a newer minor writer), a newer format version is refused."""
    try:
        d = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise Bad("not JSON")
    if not isinstance(d, dict) or d.get("format") != FORMAT:
        raise Bad("not a Zapp export")
    v = d.get("version")
    if type(v) is not int or v < 1:
        raise Bad("bad version")
    if v > VERSION:
        raise Bad("file is from a newer Zapp (format %d)" % v)
    src = d.get("data")
    if not isinstance(src, dict):
        raise Bad("no data")
    now = time.time()

    def lst(name):
        x = src.get(name, [])
        if not isinstance(x, list) or len(x) > MAX_ROWS:
            raise Bad("bad " + name)
        return x

    favs = []
    for c in lst("favourites"):
        if not _id(c):
            raise Bad("bad favourites")
        if c not in favs:
            favs.append(c)

    def titles(name):
        out, seen = [], set()
        for r in lst(name):
            if not (isinstance(r, dict) and r.get("kind") in KINDS and _id(r.get("id"))):
                raise Bad("bad " + name)
            k = (r["kind"], r["id"])
            if k not in seen:
                seen.add(k)
                out.append((r["kind"], r["id"], _ts(r.get("added"), now)))
        return out

    resume, seen = [], set()
    for r in lst("resume"):
        if not (isinstance(r, dict) and r.get("kind") in RESUME_KINDS and _id(r.get("id"))
                and _num(r.get("pos")) and _num(r.get("dur")) and 0 < r["dur"] <= 2 * 86400
                and 0 <= r["pos"] <= r["dur"] * 1.05 and (r.get("sid") is None or _id(r.get("sid")))
                and (r.get("name") is None or (isinstance(r.get("name"), str) and len(r["name"]) <= 300))):
            raise Bad("bad resume")
        k = (r["kind"], r["id"])
        if k not in seen:
            seen.add(k)
            sid = r.get("sid") if r["kind"] == "episode" else None
            resume.append((r["kind"], r["id"], sid, r.get("name"), float(min(r["pos"], r["dur"])),
                           float(r["dur"]), _ts(r.get("updated"), now)))

    st = src.get("settings", {})
    if not isinstance(st, dict):
        raise Bad("bad settings")
    sett = {}
    for k, x in st.items():  # keys this Zapp does not know (or bad values) are skipped, not fatal
        if zsettings.clean({k: x}) == {k: x}:
            sett[k] = x

    ls = src.get("layouts", {})
    if not isinstance(ls, dict) or len(ls) > 100:
        raise Bad("bad layouts")
    lays = {}
    for tab, lay in ls.items():
        key = layout_key(tab) if isinstance(tab, str) else None
        lay = clean_layout(lay)
        if key and lay is not None:
            lays[key] = lay

    data = {"favourites": favs, "watchlater": titles("watchlater"), "liked": titles("liked"), "resume": resume,
            "settings": sett, "layouts": lays}
    meta = {"exported": d.get("exported") if _num(d.get("exported")) else None,
            "zapp": d.get("zapp") if isinstance(d.get("zapp"), str) else None, "version": v}
    return {"meta": meta, "data": data}


def counts(data) -> dict:
    return {k: len(v) for k, v in data.items()}


def apply(conn, data, mode) -> None:
    """Write `data` (parse()d) in one transaction. merge: keep what is there, add what is new (favourites at the
    end, newest resume point wins, imported settings/layouts win). replace: those tables/keys emptied first.
    The play log, AerioTV progress, PIN, secret and devices are never touched."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if mode == "replace":
            for t in ("favourites", "watchlater", "liked", "resume", "settings"):
                conn.execute(f"DELETE FROM {t}")
            conn.execute("DELETE FROM meta WHERE key = 'dashboard.layout' OR key LIKE 'dashboard.layout.%'")
        have = {r[0] for r in conn.execute("SELECT channel_id FROM favourites")}
        base = conn.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM favourites").fetchone()[0]
        new = [c for c in data["favourites"] if c not in have]
        conn.executemany("INSERT INTO favourites (channel_id, pos) VALUES (?, ?)",
                         [(c, base + i) for i, c in enumerate(new)])
        for t in ("watchlater", "liked"):
            conn.executemany(f"INSERT OR IGNORE INTO {t} (kind, id, added) VALUES (?, ?, ?)", data[t])
            conn.execute(f"DELETE FROM {t} WHERE (kind, id) NOT IN "
                         f"(SELECT kind, id FROM {t} ORDER BY added DESC, id DESC LIMIT ?)", (LATER_MAX,))
        conn.executemany(
            "INSERT INTO resume (kind, item, sid, name, pos, dur, updated) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (kind, item) DO UPDATE SET sid = COALESCE(excluded.sid, sid), "
            "name = COALESCE(excluded.name, name), pos = excluded.pos, dur = excluded.dur, updated = excluded.updated "
            "WHERE excluded.updated > updated", data["resume"])
        conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                         [(k, json.dumps(v)) for k, v in data["settings"].items()])
        conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                         [(k, json.dumps(v)) for k, v in data["layouts"].items()])
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


# ---------- routes ----------
def _locked(state, fn, *a):
    """fn(stats.conn, *a) on a worker thread: one connection, one thread at a time (stats.dblock), so the
    import transaction never mixes with the event loop's writes on the main connection."""
    st = state.stats

    def run():
        with st.dblock:
            return fn(st.conn, *a)

    return asyncio.to_thread(run)


async def export_route(request):
    d = await _locked(request.app.state, export)
    name = "zapp-export-%s.json" % time.strftime("%Y%m%d-%H%M%S", time.localtime(d["exported"]))
    return Response(json.dumps(d, separators=(",", ":")), media_type="application/json",
                    headers={**NC, "Content-Disposition": f'attachment; filename="{name}"'})


async def import_route(request):
    mode = request.query_params.get("mode") or "merge"
    if mode not in ("merge", "replace"):
        return JSONResponse({"error": "bad mode"}, status_code=400)
    dry = request.query_params.get("dry") in ("1", "true")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return JSONResponse({"error": "too large"}, status_code=413)
    try:
        p = await asyncio.to_thread(parse, raw)
    except Bad as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    out = {"counts": counts(p["data"]), "mode": mode, **p["meta"]}
    if dry:
        return JSONResponse(out, headers=NC)
    s = request.app.state
    await _locked(s, apply, p["data"], mode)
    refresh(s)
    return JSONResponse({**out, "applied": True}, headers=NC)


def refresh(s):
    """Drop every in-memory copy of what an import changed."""
    sh = getattr(s, "shelves", None)
    if sh is not None:
        sh.later_gen += 1
        sh.later_body = None
        sh.liked_gen += 1
        sh.liked_body = None
        sh.seeds = (0.0, [], frozenset())
    pb = getattr(s, "playback", None)
    if pb is not None:
        pb._changed()
    sy = getattr(s, "sync", None)
    if sy is not None:
        sy.rev += 1
        sy.changed()  # favourites: push to AerioTV like a star toggle (no-op when sync is off)


ROUTES = (("/api/state/export", export_route, ["GET"]), ("/api/state/import", import_route, ["POST"]))
