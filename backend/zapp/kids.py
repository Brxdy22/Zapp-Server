"""Kid profiles + household PIN + Settings lock (0.6-dev50; PIN optional since dev51).

One household PIN, made of 4-6 D-pad directions (U D L R), so a TV remote enters it with the arrows. Only a
salted scrypt hash is stored (meta 'kid.pin'); the PIN itself is never stored, logged or echoed. Checks run off
the event loop (~50 ms) and every wrong try counts in two Limiters (per client: 5 free, global: 10 free), then an
escalating wait (2, 4, 8 ... 300 s) answered with 429 + Retry-After.

A profile marked kid (meta 'kid.p<pid>' = {"groups": [live group ids], "mcap": "PG" | null, "tcap": "TV-PG" | null})
sees only the live groups in its list (none when empty) and only movies / series with a US age rating up to its
caps (certs.py; unrated / unknown = blocked; no cap = none of that kind). kidvod.py filters every VOD answer and
checks every title id; the grid lists filter in SQL (catalog.list cap). The server refuses the rest
(refuse() below, run by main.app's middleware after the profile is known; one dict lookup for normal profiles):
Settings writes and actions, Dashboard data, backup, devices, pairing approval, profile edits, sync, VOD paths
(no cap), live channels outside its groups (main._channel). Profile 1 (Default) can never be a kid profile.

The PIN is optional: a kid profile works without one (same limits), it only makes leaving ask for it.
Leaving a kid profile needs the PIN when one is set (no PIN: free): POST /api/profiles/switch {id, pin}. Web: the login session that entered
a kid profile is locked to it (meta 'kid.lock<sid>', survives restarts), whatever cookie / header it sends
later. TV device token: its server-side profile is the lock. With LOGIN=off there is no session to lock: the
kid limits still hold for the active profile, but leaving cannot be enforced (documented gap).

Settings lock (meta 'kid.slock' = '1'): admin-only writes (auth.admin_only) also need a PIN check from the same
session within PASS_TTL s (POST /api/profiles/pin/check). The web Settings page asks for the PIN on open.

Recovery when the PIN is forgotten: start Zapp once with ZAPP_PIN_RESET=1 (clears the PIN and the Settings
lock; kid profiles stay, and with no PIN set leaving them is free until a new PIN is set).

GET  (in /api/profiles)       -> "kids": {pid: cfg}, "pin": bool, "slock": bool, "lock": pid | null
PUT  /api/profiles/pin {pin, old?}       admin: set / change (old needed when one is set)
DELETE /api/profiles/pin {old}           admin: clear (also turns the Settings lock off; kid profiles stay)
PUT  /api/profiles/slock {on}            admin: Settings lock on / off (needs a PIN)
PUT  /api/profiles/kid/<pid> {kid, groups?, mcap?, tcap?}   admin
POST /api/profiles/pin/check {pin}       anyone signed in / device: {"ok": true, "ttl"} | 403 bad_pin | 429
POST /api/profiles/switch {id, pin?}     anyone signed in / device: {"ok": true, "profile"}
"""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time

from starlette.responses import JSONResponse

from . import certs
from .auth import Limiter, _ip, _json, _locked_out
from .profiles import DEFAULT

log = logging.getLogger("zapp.kids")

PIN_RE = re.compile(r"^[UDLR]{4,6}$")
N, R, P, DK = 2 ** 14, 8, 1, 32  # scrypt cost (~50 ms, 16 MB)
PASS_TTL = 600  # s a Settings-lock PIN check stays good for that session / device
GROUPS_MAX = 2000
K_PIN, K_SLOCK, K_CFG, K_LOCK = "kid.pin", "kid.slock", "kid.p", "kid.lock"
_NS = {"Cache-Control": "no-store"}

# Paths a kid profile may never use (prefix), and ones it may only read (GET/HEAD).
# /api/playback (My Zapp rows) stays: profiles.scope_param keeps a kid on its own profile (no ?profile=all).
DENY = ("/api/settings/action/", "/api/state/", "/api/devices", "/api/device/pair/approve", "/api/stats",
        "/api/dashboard/", "/api/vod/fill", "/api/auth/sessions", "/api/vod/trailer",
        "/api/dvr/status", "/api/dvr/guard", "/api/dvr/rules", "/api/trakt",  # dev103: series rules (also under the /api/dvr/ rule)
        "/api/reports", "/api/tvapp", "/api/helper", "/api/vod/cache")  # dev139: the report queue and its fixes are admin only; sending a report is REPORT below
REPORT = "/api/reports"  # dev139: POST exactly this path = send a problem report, allowed for a kid profile
DVR_KID = ("/api/dvr/recordings",)  # dev97: the only DVR path a kid profile may use (kid OK rows only); every other
# /api/dvr/ path (status, guard, record, stop, extend, delete, kid flag, asks) is refused
# dev99: playback of one recording passes here; its handler refuses (403) a row not marked kid OK (main.py _rec_for)
DVR_KID_PLAY = re.compile(r"^/api/dvr/\d{1,12}/(info|play|release|resume|hls/[A-Za-z0-9_./-]{1,100}|subs/\d{1,2})$")
READ_ONLY = ("/api/settings", "/api/sync", "/api/profiles", "/api/hidden", "/api/sources")
ALLOW = ("/api/profiles/switch", "/api/profiles/pin/check", "/api/profiles/prefs")  # prefs: own player prefs (dev93)
VOD = ("/api/vod/", "/api/history")
MOVIE_PATHS = ("/api/vod/movies",)
SERIES_PATHS = ("/api/vod/series", "/api/vod/episodes")


def hash_pin(pin: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pin.encode(), salt=salt, n=N, r=R, p=P, dklen=DK)
    return f"scrypt${N}${R}${P}${salt.hex()}${h.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, h = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(pin.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(h) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got.hex(), h)


def clean_pin(v):
    """The PIN as a direction string, or None. Accepts "UDLR" or a list of "U"/"D"/"L"/"R"."""
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        v = "".join(v)
    if not isinstance(v, str):
        return None
    v = v.strip().upper()
    return v if PIN_RE.match(v) else None


def clean_cfg(body, old=None):
    """{"groups": [ints], "mcap": str|None, "tcap": str|None} from a body (missing keys keep old), or an error."""
    old = old or {"groups": [], "mcap": None, "tcap": None}
    out = {"groups": old.get("groups") or [], "mcap": old.get("mcap"), "tcap": old.get("tcap")}
    if "groups" in body:
        g = body["groups"]
        if not isinstance(g, list) or len(g) > GROUPS_MAX or not all(type(x) is int and x >= 0 for x in g):
            return "bad groups"
        out["groups"] = sorted(set(g))
    for key, kind in (("mcap", "movie"), ("tcap", "series")):
        if key in body:
            v = body[key]
            if v is not None and (not isinstance(v, str) or not certs.cap_rank(kind, v)):
                return f"bad {key}"
            out[key] = v.strip().upper() if v else None
    return out


class Kids:
    def __init__(self, conn):
        self.conn = conn
        if os.environ.get("ZAPP_PIN_RESET") == "1":
            conn.execute("DELETE FROM meta WHERE key IN (?, ?)", (K_PIN, K_SLOCK))
            conn.commit()
            log.warning("PIN and Settings lock cleared (ZAPP_PIN_RESET=1)")
        self.locks = {}  # web session id -> kid pid
        self.reload(locks=True)
        self.passed = {}  # ("s", sid) | ("d", did) -> until (Settings lock window)
        self.per = Limiter(5)
        self.glob = Limiter(10)

    def reload(self, locks=False):
        """(Re)read the PIN hash, Settings lock and kid configs from meta (start; after a backup import)."""
        self.pin = None  # stored hash
        self.slock = False
        cfg, self.cfg, self.ranks, self.allow = {}, {}, {}, {}
        for k, v in self.conn.execute("SELECT key, value FROM meta WHERE key LIKE 'kid.%'"):
            if k == K_PIN:
                self.pin = v
            elif k == K_SLOCK:
                self.slock = v == "1"
            elif locks and k.startswith(K_LOCK) and k[len(K_LOCK):].isdigit() and (v or "").isdigit():
                self.locks[int(k[len(K_LOCK):])] = int(v)
            elif k.startswith(K_CFG) and k[len(K_CFG):].isdigit():
                try:
                    c = clean_cfg(json.loads(v))
                except (ValueError, TypeError, AttributeError):
                    continue
                if isinstance(c, dict):
                    cfg[int(k[len(K_CFG):])] = c
        for pid, c in cfg.items():
            self._put(pid, c)

    def _put(self, pid, c):
        self.cfg[pid] = c
        self.ranks[pid] = (certs.cap_rank("movie", c.get("mcap")), certs.cap_rank("series", c.get("tcap")))
        self.allow[pid] = frozenset(c["groups"])

    def _set(self, key, value):
        if value is None:
            self.conn.execute("DELETE FROM meta WHERE key = ?", (key,))
        else:
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
        self.conn.commit()

    # ---------- hot path ----------
    def is_kid(self, pid) -> bool:
        return pid in self.cfg

    def vod_ok(self, pid) -> bool:
        r = self.ranks.get(pid)
        return r is None or any(r)

    def any_cap(self) -> bool:
        return any(any(r) for r in self.ranks.values())

    def live_ok(self, pid, group_id, adult=False) -> bool:
        a = self.allow.get(pid)
        return a is None or (group_id in a and not adult)

    def refuse(self, pid, path, method) -> bool:
        """True: a kid profile may not make this call."""
        c = self.cfg.get(pid)
        if c is None or path.startswith(ALLOW) or (path == REPORT and method == "POST"):
            return False
        if path.startswith(DENY) or (path.startswith("/api/dvr/") and path not in DVR_KID
                                     and not DVR_KID_PLAY.match(path)):
            return True
        if path.startswith(VOD) and not path.startswith("/api/vod/src/"):
            m, t = self.ranks.get(pid, (0, 0))
            if not (m or t) or (not m and path.startswith(MOVIE_PATHS)) or (not t and path.startswith(SERIES_PATHS)):
                return True
        return method not in ("GET", "HEAD") and path.startswith(READ_ONLY)

    def session_profile(self, sid, pid, profiles):
        """Web: the profile a session runs as. A session locked to a kid profile stays there; a session that
        lands on a kid profile gets locked (one meta write, once)."""
        if sid is None:
            return pid
        lk = self.locks.get(sid)
        if lk is not None:
            if lk in self.cfg and lk in profiles.rows:
                return lk
            self.unlock(sid)  # profile gone or no longer kid
            return pid
        if pid in self.cfg:
            self.locks[sid] = pid
            self._set(K_LOCK + str(sid), str(pid))
        return pid

    def unlock(self, sid):
        if self.locks.pop(sid, None) is not None:
            self._set(K_LOCK + str(sid), None)

    def prune(self, live_sids):
        """Startup: drop locks of sessions that ended."""
        for sid in [s for s in self.locks if s not in live_sids]:
            self.unlock(sid)

    # ---------- settings lock window ----------
    def pass_ok(self, key, now=None) -> bool:
        if not self.slock or self.pin is None:
            return True
        return self.passed.get(key, 0) > (now or time.time())

    # ---------- PIN checks (with backoff) ----------
    def wait(self, ck, now=None) -> float:
        now = now or time.time()
        return max(self.per.wait(ck, now), self.glob.wait("*", now))

    async def check(self, ck, pin) -> tuple:
        """(ok, wait). Wrong or malformed PIN counts as a failure. No PIN set: ok."""
        if self.pin is None:
            return True, 0
        w = self.wait(ck)
        if w:
            return False, w
        p = clean_pin(pin)
        ok = p is not None and await asyncio.to_thread(verify_pin, p, self.pin)
        now = time.time()
        if ok:
            self.per.ok(ck)
            return True, 0
        self.per.fail(ck, now)
        self.glob.fail("*", now)
        log.warning("wrong PIN (client %s)", ck)  # never the PIN
        return False, self.wait(ck, now)

    # ---------- management ----------
    def public(self):
        return {"kids": {str(k): dict(v) for k, v in self.cfg.items()}, "pin": self.pin is not None,
                "slock": self.slock and self.pin is not None}

    def set_cfg(self, pid, c):
        if c is None:
            self.cfg.pop(pid, None)
            self.allow.pop(pid, None)
            self.ranks.pop(pid, None)
            self._set(K_CFG + str(pid), None)
            for sid in [s for s, p in self.locks.items() if p == pid]:
                self.unlock(sid)
        else:
            self._put(pid, c)
            self._set(K_CFG + str(pid), json.dumps(c, separators=(",", ":")))

    def dropped(self, pid):
        """Profile pid was deleted (its meta rows went in profiles.delete_rows): forget it in memory."""
        self.cfg.pop(pid, None)
        self.allow.pop(pid, None)
        self.ranks.pop(pid, None)
        for sid in [s for s, p in self.locks.items() if p == pid]:
            self.locks.pop(sid, None)


# ---------- backup (state.py, dev65) ----------
HASH_RE = re.compile(rf"^scrypt\${N}\${R}\${P}\$[0-9a-f]{{32}}\$[0-9a-f]{{{DK * 2}}}$")


def export_cfg(conn, pid):
    """A profile's kid config for the backup file, or None (not kid / unreadable)."""
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (K_CFG + str(pid),)).fetchone()
    try:
        c = clean_cfg(json.loads(row[0])) if row else None
    except (ValueError, TypeError, AttributeError):
        return None
    return c if isinstance(c, dict) else None


def export_pin(conn):
    """{"hash", "slock"} for a whole-household backup, or None when no PIN is set. Only the salted scrypt hash
    (as stored) leaves Zapp, never the PIN."""
    rows = dict(conn.execute("SELECT key, value FROM meta WHERE key IN (?, ?)", (K_PIN, K_SLOCK)).fetchall())
    h = rows.get(K_PIN)
    if not (isinstance(h, str) and HASH_RE.match(h)):
        return None
    return {"hash": h, "slock": rows.get(K_SLOCK) == "1"}


def clean_backup_pin(v):
    """The file's {"hash", "slock"} or None. Only this Zapp's exact scrypt shape (same cost) is taken: a crafted
    file can never set a huge cost that stalls every PIN check."""
    if not isinstance(v, dict) or not isinstance(v.get("hash"), str) or not HASH_RE.match(v["hash"]):
        return None
    return {"hash": v["hash"], "slock": v.get("slock") is True}


def apply_cfg(conn, pid, c):
    """Import (inside its transaction): make pid a kid profile with config c. Default never; never un-kids."""
    if c is None or pid == DEFAULT:
        return
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                 (K_CFG + str(pid), json.dumps(c, separators=(",", ":"))))


def apply_pin(conn, p) -> bool:
    """Import (inside its transaction): the file's PIN hash (+ Settings lock) only when no PIN is set here; an
    existing PIN is never replaced or cleared by a file. True when applied."""
    if p is None or conn.execute("SELECT 1 FROM meta WHERE key = ?", (K_PIN,)).fetchone():
        return False
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (K_PIN, p["hash"]))
    if p["slock"]:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (K_SLOCK, "1"))
    return True


def delete_rows(conn, pid) -> int:
    """profiles.delete_rows part (inside its transaction): the kid config and the session locks of pid."""
    n = conn.execute("DELETE FROM meta WHERE key = ?", (K_CFG + str(pid),)).rowcount
    n += conn.execute("DELETE FROM meta WHERE key LIKE 'kid.lock%' AND value = ?", (str(pid),)).rowcount
    return n


# ---------- routes ----------
def _err(msg, code, status):
    return JSONResponse({"error": msg, "code": code}, status_code=status, headers=_NS)


def _who(request):
    """(client key for backoff / pass window, web session id | None, device id | None)."""
    st = request.scope.get("state", {})
    did = st.get("device")
    if did is not None:
        return ("d", did), None, did
    sid = st.get("sid")
    return (("s", sid) if sid is not None else ("ip", _ip(request))), sid, None


async def _check_or_err(k, ck, pin):
    ok, w = await k.check(ck, pin)
    if ok:
        return None
    if w:
        return _locked_out(w)
    return _err("wrong PIN", "bad_pin", 403)


async def pin_check(request):
    k = request.app.state.kids
    ck, _, _ = _who(request)
    d = await _json(request)
    e = await _check_or_err(k, ck, d.get("pin") if isinstance(d, dict) else None)
    if e:
        return e
    k.passed[ck] = time.time() + PASS_TTL
    if len(k.passed) > 5000:
        k.passed.clear()
    return JSONResponse({"ok": True, "ttl": PASS_TTL}, headers=_NS)


def _no_device(request):
    """Admin routes are web only: a device token skips auth.admin_only, so refuse it here."""
    if request.scope.get("state", {}).get("device") is not None:
        return _err("not allowed for devices", "device", 403)
    return None


async def pin_route(request):
    """PUT {pin, old?} set / change; DELETE {old} clear. Admin (auth.admin_only), never a kid profile."""
    if e := _no_device(request):
        return e
    k = request.app.state.kids
    ck, _, _ = _who(request)
    d = await _json(request)
    d = d if isinstance(d, dict) else {}
    if k.pin is not None:
        e = await _check_or_err(k, ck, d.get("old"))
        if e:
            return e
    if request.method == "DELETE":
        k.pin, k.slock = None, False  # kid profiles stay (leaving them is free now); the lock needs a PIN
        k._set(K_PIN, None)
        k._set(K_SLOCK, None)
        log.info("PIN cleared (%d kid profiles stay)", len(k.cfg))
        return JSONResponse({"ok": True, "pin": False}, headers=_NS)
    p = clean_pin(d.get("pin"))
    if p is None:
        return _err("PIN must be 4 to 6 directions", "bad_body", 400)
    h = await asyncio.to_thread(hash_pin, p)
    k.pin = h
    k._set(K_PIN, h)
    k.passed[ck] = time.time() + PASS_TTL  # the one who set it stays in
    log.info("PIN set")
    return JSONResponse({"ok": True, "pin": True}, headers=_NS)


async def slock_route(request):
    if e := _no_device(request):
        return e
    k = request.app.state.kids
    d = await _json(request)
    on = d.get("on") if isinstance(d, dict) else None
    if not isinstance(on, bool):
        return _err("bad body", "bad_body", 400)
    if on and k.pin is None:
        return _err("set a PIN first", "no_pin", 409)
    k.slock = on
    k._set(K_SLOCK, "1" if on else None)
    if on:
        ck, _, _ = _who(request)
        k.passed[ck] = time.time() + PASS_TTL
    return JSONResponse({"ok": True, "slock": on}, headers=_NS)


async def kid_route(request):
    """PUT /api/profiles/kid/<pid> {kid: bool, groups?, vod?}."""
    if e := _no_device(request):
        return e
    s = request.app.state
    k, pr = s.kids, s.profiles
    pid = request.path_params["pid"]
    if pid not in pr.rows:
        return _err("no such profile", "not_found", 404)
    if pid == DEFAULT:
        return _err("the default profile cannot be a kid profile", "default", 400)
    d = await _json(request, 32768)
    if not isinstance(d, dict) or not isinstance(d.get("kid", True), bool):
        return _err("bad body", "bad_body", 400)
    if d.get("kid") is False:
        k.set_cfg(pid, None)
        _changed(s, pid)
        return JSONResponse({"ok": True, "kid": None}, headers=_NS)
    c = clean_cfg(d, k.cfg.get(pid))
    if isinstance(c, str):
        return _err(c, "bad_body", 400)
    k.set_cfg(pid, c)
    _changed(s, pid)
    if k.any_cap():
        ce = getattr(s, "certs", None)
        if ce is not None:
            ce.wake()  # ratings backfill (only while a kid profile has a VOD cap)
    log.info("profile %s kid=%s groups=%d mcap=%s tcap=%s", pid, True, len(c["groups"]), c["mcap"], c["tcap"])
    return JSONResponse({"ok": True, "kid": c}, headers=_NS)


def _changed(s, pid):
    h = getattr(s, "hidden", None)  # its memo also checks the allow set by identity; drop it anyway
    if h is not None:
        h.memo.pop(pid, None)


async def switch_route(request):
    """POST {id, pin?}: change the active profile. Leaving a kid profile needs the PIN (when one is set)."""
    s = request.app.state
    k, pr = s.kids, s.profiles
    ck, sid, did = _who(request)
    d = await _json(request)
    to = d.get("id") if isinstance(d, dict) else None
    if type(to) is not int or to not in pr.rows:
        return _err("no such profile", "not_found", 404)
    cur = request.scope.get("state", {}).get("profile", DEFAULT)
    if to != cur and k.is_kid(cur):
        e = await _check_or_err(k, ck, d.get("pin"))
        if e:
            return e
    if did is not None:
        dv = s.devices
        if dv.set_profile(did, to) is None:
            return _err("no such device", "not_found", 404)
    elif sid is not None:
        k.unlock(sid)
        if k.is_kid(to):
            k.session_profile(sid, to, pr)
    return JSONResponse({"ok": True, "profile": to}, headers=_NS)


ROUTES = (("/api/profiles/pin", pin_route, ["PUT", "DELETE"]),
          ("/api/profiles/pin/check", pin_check, ["POST"]),
          ("/api/profiles/slock", slock_route, ["PUT"]),
          ("/api/profiles/kid/{pid:int}", kid_route, ["PUT"]),
          ("/api/profiles/switch", switch_route, ["POST"]))


def _raw(body: bytes):
    return body, [(b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                  (b"content-length", str(len(body)).encode())]


_KID = _raw(b'{"error":"not for kid profiles","code":"kid"}')
_PIN = _raw(b'{"error":"PIN needed","code":"pin"}')


async def _send(send, status, raw):
    await send({"type": "http.response.start", "status": status, "headers": raw[1]})
    await send({"type": "http.response.body", "body": raw[0]})


async def forbid(send):
    await _send(send, 403, _KID)


async def pin_needed(send):
    await _send(send, 403, _PIN)
