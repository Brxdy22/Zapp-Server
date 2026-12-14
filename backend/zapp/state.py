"""State export / import (Settings > Data): the user's own data as one JSON file.

In the file: settings (shared) and per profile its name / colour / emoji, favourites (ordered channel ids),
watch later, liked, Zapp resume points (recordings' too, dev105), dashboard layouts, hidden marks, channel
collections, player prefs (night mode, dev105) and, for the default profile, the EPG reminders (dev105; a file
without them leaves them alone, also on replace); kid profiles also
their kid limits ("kid": live groups + rating caps, dev65), and a whole-household export (scope=all) the household
PIN as its salted scrypt hash only plus the Settings lock ("kidpin"; 4-6 arrow presses is a small space, so the
file is as private as the PIN). Import adds / updates kid limits but never turns a kid profile back into a normal
one; the PIN is taken only with to=all and only when this Zapp has none (never replaced or cleared by a file).
Never in it: login sessions, device tokens, the play log, AerioTV progress, caches.

GET  /api/state/export?scope=active|all   -> the file (attachment): the active profile (default) or every one.
POST /api/state/import?mode=merge|replace[&dry=1][&to=<profile id>|all][&src=<n>]
     -> {"counts": {...}, "profiles": [{"name", "default", "counts"}], "exported", "zapp", "mode", "version"
         [, "applied": true]}.
     to=<id> (default: the active profile): file profile number src (default 0) goes into that profile.
     to=all: every file profile by name (the file's default profile -> Default, unknown names created).
     replace empties the target profiles' lists and layouts (and the settings) first. dry=1 only validates and
     counts (the preview). The real import is one transaction (all or nothing).
Login session required unless LOGIN=off (main.app middleware); device tokens are refused (devices.DENY).

Format v2 (0.5 profiles): data = {"settings": {...}, "profiles": [{"name", "color", "emoji", "default",
"favourites", "watchlater", "liked", "resume", "layouts"}]}. v1 files (one set of lists in data, from 0.5-dev13)
are still read: they are one profile, the default one.
"""
import asyncio
import json
import math
import time

from starlette.responses import JSONResponse, Response

from . import __version__
from . import settings as zsettings
from .settings import clean_layout, layout_key
from . import profiles as zprof
from .reqbody import capped
from .profiles import DEFAULT, layout_prefix
from . import hidden as zhidden
from . import chancolls as zcolls
from . import kids as zkids
from . import sync as zsync

FORMAT = "zapp-state"
VERSION = 2  # file format version; bump on a breaking change, keep reading older ones (1: no profiles)
MAX_BODY = 4 * 1024 * 1024
MAX_ROWS = 5000  # per list
KINDS = ("movie", "series")
RESUME_KINDS = ("movie", "episode", "rec")  # dev105: recordings' resume spots too (they are exported)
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
LISTS = ("favourites", "watchlater", "liked", "resume", "layouts")


def _profile_data(conn, pid) -> dict:
    q = lambda sql: conn.execute(sql, (pid,)).fetchall()  # noqa: E731
    out = {
        "favourites": [r[0] for r in q("SELECT channel_id FROM favourites WHERE profile_id = ? "
                                       "ORDER BY pos, channel_id")],
        "watchlater": [{"kind": k, "id": i, "added": a} for k, i, a in q(
            "SELECT kind, id, added FROM watchlater WHERE profile_id = ? ORDER BY added DESC, id DESC")],
        "liked": [{"kind": k, "id": i, "added": a} for k, i, a in q(
            "SELECT kind, id, added FROM liked WHERE profile_id = ? ORDER BY added DESC, id DESC")],
        "resume": [{"kind": k, "id": i, "sid": s, "name": n, "pos": p, "dur": d, "updated": u}
                   for k, i, s, n, p, d, u in q("SELECT kind, item, sid, name, pos, dur, updated FROM resume "
                                                "WHERE profile_id = ? ORDER BY updated DESC")],
        "layouts": {},
        "hidden": zhidden.export_marks(conn, pid),
        "collections": zcolls.export_colls(conn, pid),
    }
    pre = layout_prefix(pid)
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (pre + "prefs",)).fetchone()
    try:
        prefs = zprof.clean_prefs(json.loads(row[0])) if row else None
    except ValueError:
        prefs = None
    if prefs:
        out["prefs"] = prefs  # dev105: night mode etc.
    if pid == DEFAULT:
        row = conn.execute("SELECT value FROM meta WHERE key = 'rem.rows'").fetchone()
        try:
            rems = zsync.rems_clean(json.loads(row[0])) if row else []
        except ValueError:
            rems = []
        if rems:
            out["reminders"] = rems  # dev105: EPG reminders (default profile only, like /api/reminders)
    kid = zkids.export_cfg(conn, pid) if pid != DEFAULT else None
    if kid is not None:
        out["kid"] = kid  # dev65: kid limits (live groups, rating caps)
    for k, raw in conn.execute("SELECT key, value FROM meta WHERE key = ? OR key LIKE ?",
                               (pre + "dashboard.layout", pre + "dashboard.layout.%")):
        try:
            lay = clean_layout(json.loads(raw))
        except ValueError:
            lay = None
        tab = layout_tab(k[len(pre):])
        if lay is not None and tab:
            out["layouts"][tab] = lay
    return out


def export(conn, pids=None, household=False) -> dict:
    """The whole file as a dict: profiles pids (default: the default profile), in id order. `conn` must be used by
    this thread only (stats.conn under stats.dblock). household (scope=all): also the PIN hash + Settings lock."""
    pids = [DEFAULT] if pids is None else pids
    data = {"settings": {}, "profiles": []}
    for k, raw in conn.execute("SELECT key, value FROM settings"):
        try:
            v = json.loads(raw)
        except ValueError:
            continue
        if zsettings.clean({k: v}) == {k: v}:
            data["settings"][k] = v
    rows = {i: (n, c, e) for i, n, c, e in conn.execute("SELECT id, name, color, emoji FROM profiles")}
    for pid in sorted(pids):
        if pid not in rows:
            continue
        n, c, e = rows[pid]
        data["profiles"].append({"name": n, "color": c or zprof.DEFAULT_COLOR, "emoji": e or "",
                                 "default": pid == DEFAULT, **_profile_data(conn, pid)})
    if household:
        pin = zkids.export_pin(conn)
        if pin is not None:
            data["kidpin"] = pin
    return {"format": FORMAT, "version": VERSION, "zapp": __version__, "exported": time.time(), "data": data}


def layout_tab(key: str):
    if key == "dashboard.layout":
        return "server"
    return key[len("dashboard.layout."):] if key.startswith("dashboard.layout.") else None


# ---------- import ----------
def _lists(src, now) -> dict:
    """Clean per-profile lists of one file profile (v2 entry or v1 data). Raises Bad."""
    def lst(name):
        x = src.get(name, [])
        if not isinstance(x, list) or len(x) > MAX_ROWS:
            raise Bad("bad " + name)
        return x

    favs, fseen = [], set()
    for c in lst("favourites"):
        if not _id(c):
            raise Bad("bad favourites")
        if c not in fseen:
            fseen.add(c)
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

    ls = src.get("layouts", {})
    if not isinstance(ls, dict) or len(ls) > 100:
        raise Bad("bad layouts")
    lays = {}
    for tab, lay in ls.items():
        key = layout_key(tab) if isinstance(tab, str) else None
        lay = clean_layout(lay)
        if key and lay is not None:
            lays[key] = lay
    try:
        hid = zhidden.clean_marks(src.get("hidden"))
    except ValueError:
        raise Bad("bad hidden")
    try:
        colls = zcolls.clean_colls(src.get("collections"))
    except ValueError:
        raise Bad("bad collections")
    prefs = None  # dev105; older files have none (left alone)
    if src.get("prefs") is not None:
        prefs = zprof.clean_prefs(src["prefs"]) if src["prefs"] != {} else {}
        if prefs is None:
            raise Bad("bad prefs")
    rems = None
    if src.get("reminders") is not None:
        x = src["reminders"]
        if not isinstance(x, list) or len(x) > MAX_ROWS:
            raise Bad("bad reminders")
        rems = zsync.rems_clean(x, now)  # bad / past rows are dropped, not fatal (as the sync reader)
    kid = None
    if src.get("kid") is not None:
        kid = zkids.clean_cfg(src["kid"]) if isinstance(src["kid"], dict) else "bad"
        if isinstance(kid, str):
            raise Bad("bad kid")
    return {"favourites": favs, "watchlater": titles("watchlater"), "liked": titles("liked"), "resume": resume,
            "layouts": lays, "hidden": hid, "collections": colls, "kid": kid, "prefs": prefs,
            "reminders": rems}


def parse(raw: bytes) -> dict:
    """Validate a file: {"meta": {...}, "settings": {...}, "profiles": [{"name", "color", "emoji", "default",
    "data": clean lists}]}. Raises Bad. Bad rows are a Bad file, unknown top-level / data keys are ignored (a newer
    minor writer), a newer format version is refused. A v1 file is one profile, the default one."""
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

    st = src.get("settings", {})
    if not isinstance(st, dict):
        raise Bad("bad settings")
    sett = {}
    for k, x in st.items():  # keys this Zapp does not know (or bad values) are skipped, not fatal
        if zsettings.clean({k: x}) == {k: x}:
            sett[k] = x

    if v == 1:
        profs = [{"name": "Default", "color": zprof.DEFAULT_COLOR, "emoji": "", "default": True,
                  "data": _lists(src, now)}]
    else:
        ps = src.get("profiles", [])
        if not isinstance(ps, list) or len(ps) > zprof.MAX:
            raise Bad("bad profiles")
        profs, names = [], set()
        for p in ps:
            if not isinstance(p, dict):
                raise Bad("bad profiles")
            meta = zprof.clean_meta({k: p[k] for k in ("name", "color", "emoji") if k in p}, False)
            if isinstance(meta, str):
                raise Bad("bad profile " + meta[4:])
            if meta["name"].casefold() in names:
                raise Bad("bad profiles")
            names.add(meta["name"].casefold())
            profs.append({**meta, "default": p.get("default") is True, "data": _lists(p, now)})
        if sum(p["default"] for p in profs) > 1:
            raise Bad("bad profiles")
    for p in profs:
        if p["default"]:
            p["data"]["kid"] = None  # the default profile is never a kid profile
    meta = {"exported": d.get("exported") if _num(d.get("exported")) else None,
            "zapp": d.get("zapp") if isinstance(d.get("zapp"), str) else None, "version": v}
    return {"meta": meta, "settings": sett, "profiles": profs, "kidpin": zkids.clean_backup_pin(src.get("kidpin"))}


def counts(data, settings=None) -> dict:
    out = {k: len(data[k]) for k in LISTS}
    if data.get("collections"):
        out["collections"] = len(data["collections"])
    if data.get("kid"):
        out["kid"] = 1
    if data.get("prefs"):
        out["prefs"] = 1
    if data.get("reminders"):
        out["reminders"] = len(data["reminders"])
    if settings is not None:
        out["settings"] = len(settings)
    return out


def plan(p, to, src, rows) -> dict:
    """Which file profile goes where: {"settings", "targets": [(profile id | None (new), file profile)]}.
    rows = the existing profiles {id: {"name", ...}}. Raises Bad."""
    profs = p["profiles"]
    if to == "all":
        by = {r["name"].casefold(): i for i, r in rows.items()}
        names = set(by)
        taken = set()  # each existing profile gets one file profile at most (replace would wipe the first)
        targets = []
        for fp in profs:
            pid = DEFAULT if fp["default"] and DEFAULT not in taken else by.get(fp["name"].casefold())
            if pid is not None and pid in taken:
                pid = None
            if pid is None:  # a new profile: its name kept unique ("Name (2)")
                n, k = fp["name"], 2
                while n.casefold() in names:
                    n = f"{fp['name'][:zprof.NAME_MAX - 5]} ({k})"
                    k += 1
                names.add(n.casefold())
                if n != fp["name"]:
                    fp = {**fp, "name": n}
            else:
                taken.add(pid)
            targets.append((pid, fp))
        if len(rows) + sum(1 for pid, _ in targets if pid is None) > zprof.MAX:
            raise Bad(f"profile limit ({zprof.MAX}) reached")
        return {"settings": p["settings"], "targets": targets, "kidpin": p.get("kidpin")}
    if not profs:
        return {"settings": p["settings"], "targets": []}
    if not (0 <= src < len(profs)):
        raise Bad("bad src")
    return {"settings": p["settings"], "targets": [(to, profs[src])]}


def apply(conn, data, mode) -> list:
    """Write a plan() in one transaction. merge: keep what is there, add what is new (favourites at the end, newest
    resume point wins, imported settings/layouts win). replace: the target profiles' lists and layouts and the
    settings emptied first. The play log, AerioTV progress, login sessions and devices are never touched.
    Returns the profiles created [(id, meta)]."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    made = []
    try:
        if mode == "replace":
            conn.execute("DELETE FROM settings WHERE key NOT LIKE 'osubs.%' AND key NOT LIKE 'trakt.%'")  # dev114/116 keys
        for pid, fp in data["targets"]:
            if pid is None:
                cur = conn.execute("INSERT INTO profiles (name, color, emoji, created) VALUES (?, ?, ?, ?)",
                                   (fp["name"], fp["color"], fp["emoji"], time.time()))
                pid = cur.lastrowid
                made.append((pid, {k: fp[k] for k in ("name", "color", "emoji")}))
            _apply_one(conn, pid, fp["data"], mode)
        conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                         [(k, json.dumps(v)) for k, v in data["settings"].items()])
        zkids.apply_pin(conn, data.get("kidpin"))  # to=all only; never over a PIN set here
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return made


def _apply_one(conn, pid, data, mode):
    pre = layout_prefix(pid)
    if mode == "replace":
        for t in ("favourites", "watchlater", "liked", "resume"):
            conn.execute(f"DELETE FROM {t} WHERE profile_id = ?", (pid,))
        conn.execute("DELETE FROM meta WHERE key = ? OR key LIKE ?", (pre + "dashboard.layout",
                                                                       pre + "dashboard.layout.%"))
    have = {r[0] for r in conn.execute("SELECT channel_id FROM favourites WHERE profile_id = ?", (pid,))}
    base = conn.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM favourites WHERE profile_id = ?", (pid,)).fetchone()[0]
    new = [c for c in data["favourites"] if c not in have]
    conn.executemany("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (?, ?, ?)",
                     [(pid, c, base + i) for i, c in enumerate(new)])
    for t in ("watchlater", "liked"):
        conn.executemany(f"INSERT OR IGNORE INTO {t} (profile_id, kind, id, added) VALUES (?, ?, ?, ?)",
                         [(pid, *r) for r in data[t]])
        conn.execute(f"DELETE FROM {t} WHERE profile_id = ? AND (kind, id) NOT IN "
                     f"(SELECT kind, id FROM {t} WHERE profile_id = ? ORDER BY added DESC, id DESC LIMIT ?)",
                     (pid, pid, LATER_MAX))
    conn.executemany(
        "INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (profile_id, kind, item) DO UPDATE SET sid = COALESCE(excluded.sid, sid), "
        "name = COALESCE(excluded.name, name), pos = excluded.pos, dur = excluded.dur, updated = excluded.updated "
        "WHERE excluded.updated > updated", [(pid, *r) for r in data["resume"]])
    conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                     [(pre + k, json.dumps(v)) for k, v in data["layouts"].items()])
    zhidden.apply_marks(conn, pid, data.get("hidden"), mode == "replace")
    zcolls.apply_colls(conn, pid, data.get("collections"), mode == "replace")
    zkids.apply_cfg(conn, pid, data.get("kid"))  # adds / updates kid limits; an import never un-kids a profile
    prefs = data.get("prefs")
    if prefs is not None:  # None: an older file without prefs leaves them alone (also on replace)
        old = {}
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (pre + "prefs",)).fetchone()
        if row and mode != "replace":
            try:
                old = zprof.clean_prefs(json.loads(row[0])) or {}
            except ValueError:
                old = {}
        new = {**old, **(prefs or {})}
        if new:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                         (pre + "prefs", json.dumps(new, separators=(",", ":"))))
        else:
            conn.execute("DELETE FROM meta WHERE key = ?", (pre + "prefs",))
    rems = data.get("reminders")
    if pid == DEFAULT and rems is not None:  # same for reminders
        cur = []
        row = conn.execute("SELECT value FROM meta WHERE key = 'rem.rows'").fetchone()
        if row and mode != "replace":
            try:
                cur = json.loads(row[0])
            except ValueError:
                cur = []
        rows = zsync.rems_clean((rems or []) + (cur if isinstance(cur, list) else []), time.time())
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                     ("rem.rows", json.dumps(rows, separators=(",", ":"), ensure_ascii=False)))


def read_prefs(conn, pids) -> dict:
    """{pid: prefs} as stored (after an import), for the in-memory copy (profiles.prefs)."""
    out = {}
    for pid in pids:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (layout_prefix(pid) + "prefs",)).fetchone()
        try:
            v = zprof.clean_prefs(json.loads(row[0])) if row else None
        except ValueError:
            v = None
        out[pid] = v or {}
    return out


# ---------- routes ----------
def _locked(state, fn, *a):
    """fn(stats.conn, *a) on a worker thread: one connection, one thread at a time (stats.dblock), so the
    import transaction never mixes with the event loop's writes on the main connection."""
    st = state.stats

    def run():
        with st.dblock:
            return fn(st.conn, *a)

    return asyncio.to_thread(run)


def _rows(s):
    pr = getattr(s, "profiles", None)
    return pr.rows if pr is not None else {DEFAULT: {"id": DEFAULT, "name": "Default"}}


async def export_route(request):
    s = request.app.state
    scope = request.query_params.get("scope") or "active"
    if scope not in ("active", "all"):
        return JSONResponse({"error": "bad scope"}, status_code=400)
    pids = sorted(_rows(s)) if scope == "all" else [zprof.of(request)]
    d = await _locked(s, export, pids, scope == "all")
    name = "zapp-export-%s.json" % time.strftime("%Y%m%d-%H%M%S", time.localtime(d["exported"]))
    return Response(json.dumps(d, separators=(",", ":")), media_type="application/json",
                    headers={**NC, "Content-Disposition": f'attachment; filename="{name}"'})


async def import_route(request):
    qp = request.query_params
    mode = qp.get("mode") or "merge"
    if mode not in ("merge", "replace"):
        return JSONResponse({"error": "bad mode"}, status_code=400)
    dry = qp.get("dry") in ("1", "true")
    s = request.app.state
    rows = _rows(s)
    to = qp.get("to") or str(zprof.of(request))
    if to != "all":
        to = int(to) if to.isdigit() and len(to) < 12 else None
        if to not in rows:
            return JSONResponse({"error": "unknown profile"}, status_code=400)
    src = qp.get("src") or "0"
    if not (src.isdigit() and len(src) < 4):
        return JSONResponse({"error": "bad src"}, status_code=400)
    raw = await capped(request, MAX_BODY)
    if raw is None:
        return JSONResponse({"error": "too large"}, status_code=413)
    try:
        p = await asyncio.to_thread(parse, raw)
        pl = plan(p, to, int(src), rows)
    except Bad as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    tot = {k: 0 for k in LISTS}
    for _pid, fp in pl["targets"]:
        for k, n in counts(fp["data"]).items():
            tot[k] = tot.get(k, 0) + n
    tot["settings"] = len(p["settings"])
    if pl.get("kidpin"):
        tot["pin"] = 1
    out = {"counts": tot, "mode": mode, **p["meta"],
           "profiles": [{"name": fp["name"], "default": fp["default"], "counts": counts(fp["data"])}
                        for fp in p["profiles"]]}
    if dry:
        return JSONResponse(out, headers=NC)
    made = await _locked(s, apply, pl, mode)
    pr = getattr(s, "profiles", None)
    if pr is not None:
        for pid, m in made:
            pr.rows[pid] = {"id": pid, **m, "created": time.time()}
    pids = [pid for pid, _ in pl["targets"] if pid is not None] + [pid for pid, _ in made]
    if pr is not None and pids:
        for pid, v in (await _locked(s, read_prefs, pids)).items():
            if v:
                pr.prefs[pid] = v
            else:
                pr.prefs.pop(pid, None)
    refresh(s, pids)
    return JSONResponse({**out, "applied": True}, headers=NC)


def refresh(s, pids=()):
    """Drop every in-memory copy of what an import changed."""
    hd = getattr(s, "hidden", None)
    if hd is not None:
        hd.reload()
    cc = getattr(s, "chancolls", None)
    if cc is not None:
        cc.reload()
    kd = getattr(s, "kids", None)
    if kd is not None:
        kd.reload()  # kid limits / PIN from the file (hidden's memo sees the new allow sets by identity)
    sh = getattr(s, "shelves", None)
    if sh is not None:
        sh.changed()
    pb = getattr(s, "playback", None)
    if pb is not None:
        pb._changed()
    sy = getattr(s, "sync", None)
    if sy is not None and DEFAULT in pids:
        sy.rev += 1
        sy.rem_rev = getattr(sy, "rem_rev", 0) + 1  # dev105: reminders may have come from the file (devices refetch /api/reminders)
        sy.changed()  # favourites: push to Dispatcharr like a star toggle (no-op when sync is off)


ROUTES = (("/api/state/export", export_route, ["GET"]), ("/api/state/import", import_route, ["POST"]))
